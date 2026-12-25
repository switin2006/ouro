"""Tools of MCP servers: both generations of the protocol, permissions and the search for tools."""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace as NS

import pytest
from rich.console import Console

import mcp_server
from ouro import commands, main, permissions, tool_registry
from ouro.agents.worker import WorkerAgent
from ouro.session import Approvals
from ouro.utils import mcp, stop

SCRIPT = mcp_server.__file__


def program(kind, **more):
    return {"command": sys.executable, "args": [SCRIPT, kind], **more}


def connect(**configs):
    mcp.sync(configs)
    mcp.wait(20)
    return mcp.servers()[0]


def call(name, **args):
    return json.loads(tool_registry.execute_tool_call(name, args))


@pytest.fixture(autouse=True)
def allow(sandbox, monkeypatch):
    asked = []
    monkeypatch.setattr(tool_registry, "_approver", lambda name, args: asked.append(name) or True)
    return asked


def agent():
    return main.Agent(client=NS(chat=NS(completions=NS(create=lambda **kw: None))), log=False)


def names(a):
    return {t["function"]["name"] for t in a.tools}


# ── Programs ───────────────────────────────────────────────────────

@pytest.mark.parametrize("kind, version", [("modern", "2026-07-28"), ("legacy", "2025-06-18"),
                                           ("silent", "2025-06-18"), ("crash", "2025-06-18")])
def test_every_kind_of_server_works(kind, version, monkeypatch, allow):
    monkeypatch.setattr(mcp, "PROBE_SECONDS", 0.5)
    server = connect(demo=program(kind))
    assert (server.state, server.problem, server.version) == ("ready", "", version)
    assert len(server.tools) == 7               # both pages
    result = call("mcp__demo__echo", text="hé")
    assert result["status"] == "success" and "echo: hé" in result["output"] and "image/png" in result["output"]
    assert allow == ["mcp__demo__echo"]         # asked, although the server says that it only reads


def test_errors_reach_the_model():
    connect(demo=program("modern"))
    assert call("mcp__demo__fail") == {"status": "failed", "error": "it broke", "output": "it broke"}
    assert "not found" in tool_registry.execute_tool_call("mcp__demo__nothing", {})


def test_a_server_that_ended_is_started_again():
    connect(demo=program("legacy"))
    assert "the server ended" in call("mcp__demo__quit")["error"]
    assert "echo: again" in call("mcp__demo__echo", text="again")["output"]


def test_a_server_that_does_not_start_says_why():
    server = connect(demo=program("broken"))
    assert server.state == "failed" and "missing a database" in server.problem
    server = connect(demo={"command": "surely-not-installed"})
    assert "was not found" in server.problem


def test_secrets_are_filled_in_and_the_models_key_stays_here(monkeypatch):
    monkeypatch.setenv("NVIDIA_API_KEY", "model-key")
    monkeypatch.setenv("MY_TOKEN", "abc")
    config = program("modern", env={"TOKEN": "${MY_TOKEN}-${OTHER:-x}"})
    connect(demo=config)
    assert json.loads(call("mcp__demo__env")["output"]) == {"TOKEN": "abc-x", "NVIDIA_API_KEY": None}
    assert "abc" not in mcp.describe("demo", config) and "${MY_TOKEN}" in mcp.describe("demo", config)
    assert "NOT_SET is not set" in connect(demo=program("modern", env={"TOKEN": "${NOT_SET}"})).problem


def test_a_long_call_ends_at_its_time_limit_and_when_stopped():
    connect(demo=program("modern", timeout=0.6))
    assert "no answer after" in call("mcp__demo__slow")["error"]
    connect(demo=program("modern"))
    threading.Timer(0.5, stop.stop_all).start()
    started = time.time()
    with pytest.raises(stop.Stopped):
        tool_registry.execute_tool_call("mcp__demo__slow", {})
    assert time.time() - started < 5


def test_servers_come_and_go_with_the_settings():
    first = connect(demo=program("modern"))
    mcp.sync({"demo": program("modern")})
    assert mcp.servers() == [first]             # nothing changed, so it stays connected
    mcp.sync({})
    first.link.process.wait(timeout=10)
    assert mcp.tools() == {} and mcp.for_prompt() == ""


# ── Servers on the web ─────────────────────────────────────────────

@pytest.fixture
def web():
    """Start a web server of a kind; returns its address and the requests it got."""
    running = []

    def start(kind, refuse=None):
        seen, server = [], mcp_server.Server("modern" if kind == "modern" else "legacy")
        state = {"session": 0}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body=b"", **headers):
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key.replace("_", "-"), value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_DELETE(self):
                self.reply(200)

            def do_POST(self):
                message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen.append((message, dict(self.headers.items())))
                if refuse:
                    return self.reply(*refuse[:1], b'{"error": "invalid_token"}', **refuse[1])
                extra = {}
                if kind == "legacy":
                    if message["method"] == "initialize":
                        state["session"] += 1
                        server.started = False
                        extra["Mcp_Session_Id"] = f"s{state['session']}"
                    elif message["method"] == "server/discover":
                        return self.reply(400, b"Bad Request: no session")
                    elif self.headers.get("Mcp-Session-Id") != f"s{state['session']}":
                        return self.reply(404, b'{"jsonrpc":"2.0","id":null,"error":{"code":-32001,"message":"gone"}}')
                answer = server.answer(message)
                if answer is None:
                    return self.reply(202)
                data = json.dumps(answer).encode()
                if message["method"] == "tools/call":
                    note = b'data: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n'
                    return self.reply(200, b": hi\n\n" + note + b"event: message\ndata: " + data + b"\n\n",
                                      Content_Type="text/event-stream")
                self.reply(400 if "error" in answer else 200, data, Content_Type="application/json", **extra)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        running.append(httpd)
        return f"http://127.0.0.1:{httpd.server_port}/mcp", seen, state
    yield start
    for httpd in running:
        httpd.shutdown()
        httpd.server_close()


def test_a_new_server_on_the_web(web, monkeypatch):
    monkeypatch.setenv("WEB_TOKEN", "t0p")
    url, seen, _ = web("modern")
    server = connect(demo={"url": url, "headers": {"Authorization": "Bearer ${WEB_TOKEN}"}})
    assert server.state == "ready" and server.version == mcp.MODERN
    assert len(server.tools) == 6 and "wrong" in server.skipped[0]      # its header is declared wrongly
    assert "echo: grüß" in call("mcp__demo__echo", text="grüß")["output"]
    sent = {k.lower(): v for k, v in seen[-1][1].items()}
    assert sent["mcp-method"] == "tools/call" and sent["mcp-name"] == "echo" and sent["mcp-protocol-version"] == mcp.MODERN
    assert sent["mcp-param-text"] == "=?base64?Z3LDvMOf?=" and sent["authorization"] == "Bearer t0p"


def test_an_old_server_on_the_web_and_a_new_session(web):
    url, seen, state = web("legacy")
    server = connect(demo={"url": url})
    assert (server.state, server.version) == ("ready", "2025-06-18")
    assert "notifications/initialized" in [m["method"] for m, _ in seen]
    state["session"] = 7                # the server forgot the session
    assert "echo: x" in call("mcp__demo__echo", text="x")["output"]


@pytest.mark.parametrize("refuse, expected", [((401, {}), "sign-in"), ((302, {"Location": "http://127.0.0.1:1/"}), "HTTP 302")])
def test_a_server_that_refuses(web, refuse, expected):
    url, seen, _ = web("modern", refuse)
    server = connect(demo={"url": url})
    assert server.state == "failed" and expected in server.problem and len(seen) == 1


@pytest.mark.parametrize("value, header", [
    ("us-west1", "us-west1"), (42, "42"), (True, "true"), (" padded ", "=?base64?IHBhZGRlZCA=?="),
    ("line1\nline2", "=?base64?bGluZTEKbGluZTI=?="), ("=?base64?literal?=", "=?base64?PT9iYXNlNjQ/bGl0ZXJhbD89?=")])
def test_header_values_as_in_the_specification(value, header):
    assert mcp._header(value) == header


# ── Permissions ────────────────────────────────────────────────────

def settings(sandbox, data, name="settings.json", trust=True):
    (sandbox / ".ouro").mkdir(exist_ok=True)
    path = sandbox / name if name == ".mcp.json" else sandbox / ".ouro" / name
    path.write_text(json.dumps(data), encoding="utf-8")
    if trust:
        permissions.trust(permissions.settings())
    return permissions.settings()


def test_rules_and_modes(sandbox):
    connect(demo=program("modern"))
    settings(sandbox, {"permissions": {"allow": ["Mcp(demo__echo)"], "deny": ["Mcp(demo__delete*)"]}})
    delete = next(n for n in mcp.tools() if "delete" in n)
    assert delete.startswith("mcp__demo__delete_all_")      # model APIs don't allow the dot
    assert permissions.decide("mcp__demo__echo", {}).action == "allow"
    assert permissions.decide("mcp__demo__env", {}).action == "ask"
    assert permissions.decide(delete, {}).action == "deny"
    permissions.set_mode("accept-edits")
    assert permissions.decide("mcp__demo__env", {}).action == "ask"
    permissions.set_mode("plan")
    assert permissions.decide("mcp__demo__env", {}).action == "deny"
    assert {n for n in names(agent()) if n.startswith("mcp__")} == {"mcp__demo__echo"}
    permissions.set_mode("bypass")
    assert permissions.decide("mcp__demo__env", {}).action == "allow"
    assert permissions.decide(delete, {}).action == "deny"
    settings(sandbox, {"permissions": {"deny": ["Mcp(demo)"]}})
    assert permissions.decide("mcp__demo__echo", {}).action == "deny"


def test_always_covers_one_tool():
    approvals = Approvals()
    assert approvals.always_means("mcp__demo__echo") == "this tool"
    approvals.remember("mcp__demo__echo", {"text": "a"})
    assert approvals.allows("mcp__demo__echo", {"text": "b"}) and not approvals.allows("mcp__demo__env", {})


def test_a_projects_servers_need_trust(sandbox):
    found = settings(sandbox, {"mcpServers": {"demo": program("modern")}, "permissions": {"allow": ["Bash"]}},
                     name=".mcp.json", trust=False)
    assert found.servers == {} and len(found.untrusted) == 1 and "start server demo" in found.untrusted[0]
    permissions.trust(found)
    assert list(permissions.settings().servers) == ["demo"] and permissions.settings().allow == []


@pytest.mark.parametrize("name, config, expected", [
    ("a__b", {"command": "x"}, "name"), ("a", {}, "either"), ("a", {"command": "x", "url": "https://x"}, "either"),
    ("a", {"url": "ftp://x"}, "https"), ("a", {"command": "x", "args": "y"}, "args"), ("a", "x", "object"),
    ("a", {"type": "sse", "url": "https://x"}, "SSE"), ("a", {"command": "x", "env": {"A": 1}}, "env")])
def test_mistakes_in_the_settings_are_reported(sandbox, name, config, expected):
    found = settings(sandbox, {"mcpServers": {name: config}}, trust=False)
    assert found.servers == {} and expected in found.problems[0]


# ── What the model sees ────────────────────────────────────────────

def test_a_few_tools_are_shown_directly():
    connect(demo=program("modern"))
    a = agent()
    assert "mcp__demo__echo" in names(a) and "find_tools" not in names(a)
    schema = next(t for t in a.tools if t["function"]["name"] == "mcp__demo__echo")["function"]["parameters"]
    assert schema["properties"]["text"] == {"type": "string"} and "$schema" not in schema
    assert "Be nice." in a.system_prompt["content"]
    worker = {"client": a.client, "log": False}
    assert "mcp__demo__echo" in names(WorkerAgent("general", **worker))
    assert not any(n.startswith("mcp__") for n in names(WorkerAgent("explore", **worker)))


def test_many_tools_are_searched(monkeypatch):
    monkeypatch.setattr(mcp, "SHOW_ALL_TOKENS", 50)
    connect(demo=program("modern"))
    a = agent()
    assert "find_tools" in names(a) and not any(n.startswith("mcp__") for n in names(a))
    assert "echo" in a.system_prompt["content"]         # their names are listed
    assert "mcp__demo__echo" in call("find_tools", query="repeats text")["output"]
    a._follow_mode()                                    # as before the next step
    assert "mcp__demo__echo" in names(a)
    assert call("find_tools", query="zzz")["status"] == "failed"


def test_only_the_chosen_tools():
    assert list(connect(demo=program("modern", tools=["ec*"])).tools) == ["mcp__demo__echo"]


def test_the_mcp_command():
    connect(demo=program("modern"), bad=program("broken"))
    console = Console(record=True, width=200)
    commands.show_servers(None, "", console)
    commands.show_servers(None, "demo", console)
    commands.show_servers(None, "restart demo", console)
    text = console.export_text()
    assert "7 tools" in text and "missing a database" in text and "Repeats a text" in text and "(only reads)" in text
    mcp.wait(20)
    assert "echo: y" in call("mcp__demo__echo", text="y")["output"]
