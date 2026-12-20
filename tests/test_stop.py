"""Tests for live replies, and for stopping a request half-way."""
import json
import sys
import threading
import time
from types import SimpleNamespace as NS

import pytest

from ouro import agents, main
from ouro.tools.bash import bash_tool
from ouro.utils import stop


def chunk(text=None, calls=None, finish=None, usage=None):
    return NS(choices=[NS(delta=NS(content=text, tool_calls=calls), finish_reason=finish)], usage=usage)


def piece(index, id=None, name=None, arguments=None):
    return NS(index=index, id=id, function=NS(name=name, arguments=arguments))


def streaming_agent(*streams):
    """An agent whose model streams `streams`, one per call."""
    replies = iter(streams)
    client = NS(chat=NS(completions=NS(create=lambda **kwargs: iter(next(replies)))))
    return main.Agent(client=client, log=False, stream=True)


def kinds(events):
    return [(e.type, e.content) for e in events if e.type in ("text", "text_reset", "answer", "error")]


# ── Live replies ───────────────────────────────────────────────────

def test_text_arrives_in_pieces_and_then_whole():
    usage = NS(prompt_tokens=5, completion_tokens=2)
    agent = streaming_agent([chunk("Hel"), chunk("lo"), chunk(finish="stop"), NS(choices=[], usage=usage)])
    events = list(agent.chat("hi"))
    assert kinds(events) == [("text", "Hel"), ("text", "lo"), ("answer", "Hello")]
    assert events[-1].content["prompt_tokens"] == 5


@pytest.mark.parametrize("pieces", [
    # in parts, the way OpenAI-style servers send them
    [[piece(0, "a", "grep_tool", '{"q'), piece(1, "b", "glob_tool", "{}")], [piece(0, arguments='": 1}')]],
    # whole calls without an index
    [[piece(None, "a", "grep_tool", '{"q": 1}')], [piece(None, "b", "glob_tool", "{}")]],
])
def test_tool_calls_are_put_together(monkeypatch, pieces):
    ran = []
    monkeypatch.setattr(agents.core, "execute_tool_call", lambda name, args: ran.append((name, args)) or "ok")
    agent = streaming_agent([*(chunk(calls=p) for p in pieces), chunk(finish="tool_calls")],
                            [chunk("done", finish="stop")])
    list(agent.chat("search"))
    assert sorted(ran, key=str) == [("glob_tool", {}), ("grep_tool", {"q": 1})]
    assert [tc["id"] for tc in agent.memory.messages[2]["tool_calls"]] == ["a", "b"]


def test_a_dropped_connection_starts_the_reply_over(monkeypatch):
    monkeypatch.setattr(agents.core.time, "sleep", lambda s: None)
    agent = streaming_agent([chunk("Hal")], [chunk("Hello", finish="stop")])
    assert kinds(agent.chat("hi")) == [
        ("text", "Hal"), ("text_reset", ""), ("text", "Hello"), ("answer", "Hello")]


# ── Commands ───────────────────────────────────────────────────────

def python(code):
    return f'"{sys.executable}" -c "{code}"'


def test_time_limit_ends_the_command(sandbox):
    start = time.time()
    result = json.loads(bash_tool(python("import time; time.sleep(30)"), timeout=500))
    assert result["error"] == "Command timed out"
    assert time.time() - start < 10


def test_time_limit_ends_what_the_command_started(sandbox):
    (sandbox / "child.py").write_text("import time\ntime.sleep(4)\nopen('late.txt', 'w').close()\n")
    (sandbox / "parent.py").write_text(
        "import subprocess, sys\nsubprocess.run([sys.executable, 'child.py'])\n")
    json.loads(bash_tool(f'"{sys.executable}" parent.py', timeout=2000))
    time.sleep(4)
    assert not (sandbox / "late.txt").exists()


def test_a_command_gets_no_input(sandbox):
    assert json.loads(bash_tool(python("input()"), timeout=10_000))["exit_code"] == 1


def test_output_is_kept(sandbox):
    result = json.loads(bash_tool(python("print('x' * 200000)")))
    assert len(result["stdout"]) == 200_000


def test_stop_all_ends_a_running_command(sandbox):
    threading.Timer(0.5, stop.stop_all).start()
    start = time.time()
    with pytest.raises(stop.Stopped):
        stop.run([sys.executable, "-c", "import time; time.sleep(30)"], timeout=60)
    assert time.time() - start < 10


# ── Stopping a request ─────────────────────────────────────────────

def test_conversation_is_valid_after_a_stop_during_tools(monkeypatch):
    def interrupted(name, args):
        raise KeyboardInterrupt
    monkeypatch.setattr(agents.core, "execute_tool_call", interrupted)
    agent = streaming_agent([chunk(calls=[piece(0, "a", "bash_tool", "{}"), piece(1, "b", "bash_tool", "{}")]),
                             chunk(finish="tool_calls")], [chunk("ok", finish="stop")])
    with pytest.raises(KeyboardInterrupt):
        list(agent.chat("run it"))
    agent.stop()
    messages = agent.memory.messages[1:]
    assert [m["role"] for m in messages] == ["user", "assistant", "tool", "tool", "assistant"]
    assert [m["tool_call_id"] for m in messages[2:4]] == ["a", "b"]
    assert kinds(agent.chat("go on"))[-1] == ("answer", "ok")


def test_stop_while_waiting_for_the_model_ends_a_worker():
    release = threading.Event()

    def create(**kwargs):
        release.wait(20)

    agent = main.Agent(client=NS(chat=NS(completions=NS(create=create))), log=False)
    threading.Timer(0.5, stop.stop_all).start()
    start = time.time()
    assert ("error", "Stopped by the user.") in kinds(agent.chat("task"))
    assert time.time() - start < 5
    assert [m["role"] for m in agent.memory.messages] == ["system", "user", "assistant"]
    release.set()


def test_stopping_after_an_answer_changes_nothing():
    agent = streaming_agent([chunk("hi", finish="stop")])
    list(agent.chat("hello"))
    before = list(agent.memory.messages)
    agent.stop()
    assert agent.memory.messages == before
