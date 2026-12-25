"""Commands of the user that run before and after tools, requests and answers."""
import json
import sys
from types import SimpleNamespace as NS

import pytest

from ouro import main, permissions, tool_registry
from ouro.utils import file_state


@pytest.fixture
def hook(sandbox, monkeypatch):
    """Set hooks; each command is a small Python script."""
    file_state.forget()
    monkeypatch.setattr(tool_registry, "_approver", lambda name, args: True)
    scripts, hooks = [], {}

    def add(event, code, match=None, trust=True):
        script = f"hook{len(scripts)}.py"
        scripts.append(script)
        (sandbox / script).write_text("import sys, json\ndata = json.load(sys.stdin)\n" + code, encoding="utf-8")
        hooks.setdefault(event, []).append({"run": f'"{sys.executable}" {script}', **({"match": match} if match else {})})
        (sandbox / ".ouro").mkdir(exist_ok=True)
        (sandbox / ".ouro" / "settings.json").write_text(json.dumps({"hooks": hooks}), encoding="utf-8")
        if trust:
            permissions.trust(permissions.settings())
        return permissions.settings()
    return add


def call(name, **args):
    return json.loads(tool_registry.execute_tool_call(name, args))


def agent_with(*replies):
    seen, replies = [], list(replies)

    def create(**kwargs):
        seen.append([dict(m) for m in kwargs["messages"]])
        return NS(choices=[NS(message=NS(content=replies.pop(0), tool_calls=None), finish_reason="stop")], usage=None)
    return main.Agent(client=NS(chat=NS(completions=NS(create=create))), log=False), seen


def test_a_failing_hook_stops_the_tool_before_anyone_is_asked(hook, sandbox, monkeypatch):
    asked = []
    monkeypatch.setattr(tool_registry, "_approver", lambda name, args: asked.append(name) or True)
    hook("before_tool", "print('no secrets in', data['args']['file_path'])\nsys.exit(1)", "Edit(config/**)")
    result = call("write_file", file_path="config/a.txt", content="x")
    assert result["status"] == "failed" and "no secrets in config/a.txt" in result["error"]
    assert asked == [] and not (sandbox / "config").exists()
    assert call("write_file", file_path="other.txt", content="x")["status"] == "success"


def test_a_command_hidden_in_a_chain_is_matched(hook):
    hook("before_tool", "sys.exit('not today')", "Bash(git commit*)")
    assert "not today" in call("bash_tool", command="echo hi && git commit -m x")["error"]


def test_after_tool_tells_the_model(hook):
    hook("after_tool", "print('tool was', data['tool'])\nsys.exit(1)")
    raw = tool_registry.execute_tool_call("bash_tool", {"command": "echo hello"})
    text = tool_registry.format_for_model("bash_tool", raw)
    assert "hello" in text and "tool was bash_tool" in text


def test_a_hook_that_succeeds_changes_nothing(hook):
    hook("after_tool", "print('fine')")
    assert "hooks_failed" not in call("write_file", file_path="a.txt", content="x")


def test_before_request_adds_or_refuses(hook):
    hook("before_request", "print('branch: main')")
    agent, seen = agent_with("ok")
    list(agent.chat("hello"))
    assert seen[0][-1]["content"].startswith("hello") and "branch: main" in seen[0][-1]["content"]
    hook("before_request", "sys.exit('closed on Sundays')")
    agent, seen = agent_with()
    events = list(agent.chat("hello"))
    assert seen == [] and "closed on Sundays" in events[0].content and len(agent.memory.messages) == 1


def test_after_answer_sends_it_back_once(hook):
    hook("after_answer", "sys.exit('2 tests fail')")
    agent, seen = agent_with("done", "really done")
    answers = [e.content for e in agent.chat("do it") if e.type == "answer"]
    assert answers == ["really done"] and "2 tests fail" in seen[1][-1]["content"]


def test_a_projects_hooks_need_trust(hook, sandbox):
    settings = hook("before_request", "open('ran.txt', 'w')", trust=False)
    assert settings.hooks == [] and settings.untrusted
    agent, _ = agent_with("ok")
    list(agent.chat("hello"))
    assert not (sandbox / "ran.txt").exists()


def test_mistakes_in_hooks_are_reported(sandbox):
    (sandbox / ".ouro").mkdir()
    (sandbox / ".ouro" / "settings.json").write_text(json.dumps({"hooks": {
        "on_monday": [{"run": "x"}], "before_tool": [{"match": "Shell(x)", "run": "x"}, {"match": "Bash"}],
        "after_answer": [{"match": "Bash", "run": "x"}]}}), encoding="utf-8")
    settings = permissions.settings()
    assert len(settings.problems) == 4 and settings.hooks == [] and settings.untrusted == []
