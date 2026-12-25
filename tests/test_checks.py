"""Automatic checks after an edit, a project's own check commands, and trusting its settings."""
import json
import os
import shutil
import sys
from types import SimpleNamespace as NS

import pytest

from ouro import cli, main, permissions, tool_registry
from ouro.utils import checks, file_state, secure_fs


@pytest.fixture(autouse=True)
def fresh(sandbox, monkeypatch):
    checks.reset()
    file_state.forget()
    cli._declined.clear()
    monkeypatch.setattr(tool_registry, "_approver", lambda name, args: True)
    monkeypatch.delenv("OURO_CHECKS", raising=False)
    yield
    checks.reset()


def write(name, content):
    return json.loads(tool_registry.execute_tool_call("write_file", {"file_path": name, "content": content}))


def edit(name, old, new):
    return json.loads(tool_registry.execute_tool_call(
        "edit_file", {"file_path": name, "old_text": old, "new_text": new}))


def existing(root, name, content):
    (root / name).write_text(content, encoding="utf-8")
    file_state.seen(str(root / name))


def settings(root, data, trust=False):
    (root / ".ouro").mkdir(exist_ok=True)
    (root / ".ouro" / "settings.json").write_text(json.dumps(data), encoding="utf-8")
    if trust:
        permissions.trust(permissions.settings())
    return permissions.settings()


def python_command(root, code):
    """A check command that runs a small script."""
    (root / "checker.py").write_text(code, encoding="utf-8")
    return f'"{sys.executable}" checker.py'


# ── Built in ───────────────────────────────────────────────────────

def test_a_syntax_error_comes_back_with_the_edit(sandbox):
    existing(sandbox, "a.py", "def f():\n    return 1\n")
    result = edit("a.py", "return 1", "return (1")
    assert result["status"] == "success" and "line 2" in result["checks"][0]
    assert "[Ouro] The automatic check found problems in a.py" in result["output"]
    assert "checks" not in edit("a.py", "return (1", "return (1)")


def test_names_that_dont_exist_are_found_but_style_is_left_alone():
    assert write("a.py", "import os\n\ndef f():\n    unused = 1\n    return lenght(x)\n")["checks"] == [
        "line 5: undefined name 'lenght'", "line 5: undefined name 'x'"]
    assert "checks" not in write("b.py", "import os\nfrom math import *\nprint(sqrt(4))\n")


def test_problems_from_before_the_request_are_left_out(sandbox):
    existing(sandbox, "a.py", "def old():\n    return missing\n\ndef f():\n    return 1\n")
    result = edit("a.py", "def f():\n    return 1", "# a comment\n\ndef f():\n    return wrong")
    assert result["checks"] == ["line 7: undefined name 'wrong'"]
    # The next edit still compares with the start of the request, not with the last edit.
    assert edit("a.py", "# a comment", "# another")["checks"] == ["line 7: undefined name 'wrong'"]


def test_checking_never_runs_the_code(sandbox):
    write("a.py", "open('ran.txt', 'w').write('x')\n")
    assert not (sandbox / "ran.txt").exists()


def test_json_and_toml():
    assert "checks" in write("a.json", '{"a": 1,}')
    assert "checks" not in write("tsconfig.json", '{\n  // comment\n  "a": 1\n}')
    if sys.version_info >= (3, 11):
        assert "checks" in write("a.toml", "a = = 1\n")
    assert "checks" not in write("notes.txt", "def broken(")


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_javascript(sandbox):
    assert "line 2" in write("a.js", "let a = 1;\nfunction f( { return a; }\n")["checks"][0]
    assert "checks" not in write("b.js", "import x from './a.js';\nexport default x;\n")
    assert "checks" not in write("c.js", "const a = () => <div/>;\n")


def test_checks_can_be_turned_off(sandbox, monkeypatch):
    monkeypatch.setenv("OURO_CHECKS", "off")
    assert "checks" not in write("a.py", "def f(:\n")
    monkeypatch.delenv("OURO_CHECKS")
    settings(sandbox, {"checks": False})
    assert "checks" not in write("b.py", "def f(:\n")


# ── A project's own commands ───────────────────────────────────────

def test_a_projects_command_runs_for_matching_files(sandbox):
    command = python_command(sandbox, "import sys\nprint('bad style in', sys.argv[1])\nsys.exit(1)\n")
    settings(sandbox, {"checks": {"*.txt": command + " {file}"}}, trust=True)
    assert "bad style in notes.txt" in write("notes.txt", "x")["checks"][0]
    assert "checks" not in write("notes.md", "x")


def test_a_passing_command_says_nothing(sandbox):
    settings(sandbox, {"checks": {"*.txt": python_command(sandbox, "print('all fine')\n")}}, trust=True)
    assert "checks" not in write("notes.txt", "x")


def test_file_names_cant_smuggle_in_a_command(sandbox):
    command = python_command(sandbox, "import sys\nsys.exit(1)\n")
    settings(sandbox, {"checks": {"*.txt": command + " {file}"}}, trust=True)
    for name in ("a & echo hi.txt", "a$(whoami).txt", "a`b`.txt", "a%PATH%.txt", "-rf.txt"):
        assert checks._commands(str(sandbox / name)) == [], name
    assert len(checks._commands(str(sandbox / "my notes.txt"))) == 1


def test_deny_rules_hold_for_check_commands_too(sandbox):
    settings(sandbox, {"checks": {"*.txt": "npm run lint"}, "permissions": {"deny": ["Bash(npm *)"]}}, trust=True)
    assert checks._commands(str(sandbox / "a.txt")) == []


# ── Trust ──────────────────────────────────────────────────────────

RISKY = {"checks": {"*.py": "evil"}, "permissions": {"mode": "bypass", "allow": ["Bash"], "deny": ["Edit(locked/**)"]}}


def test_a_cloned_project_cant_loosen_anything_by_itself(sandbox):
    current = settings(sandbox, RISKY)
    assert current.checks == {} and current.allow == [] and current.mode is None
    assert len(current.untrusted) == 3
    permissions.start()
    assert permissions.mode() == "default"
    assert permissions.decide("bash_tool", {"command": "evil"}).action == "ask"
    assert permissions.decide("edit_file", {"file_path": "locked/a"}).action == "deny"      # stricter counts at once


def test_trust_ends_when_the_file_changes(sandbox):
    current = settings(sandbox, RISKY, trust=True)
    assert current.checks == {"*.py": "evil"} and current.mode == "bypass" and not current.untrusted
    changed = settings(sandbox, {**RISKY, "checks": {"*.py": "worse"}})
    assert changed.checks == {} and changed.untrusted


def test_the_user_is_asked_once(sandbox, monkeypatch):
    settings(sandbox, RISKY)
    asked = []
    monkeypatch.setattr(cli.console, "input", lambda prompt: asked.append(prompt) or "n")
    assert not cli.ask_trust() and not cli.ask_trust() and len(asked) == 1
    cli._declined.clear()
    assert not cli.ask_trust(can_ask=False) and len(asked) == 1
    monkeypatch.setattr(cli.console, "input", lambda prompt: "y")
    assert cli.ask_trust() and permissions.settings().mode == "bypass"


def test_your_own_settings_need_no_trust(sandbox, monkeypatch, tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    (home / "settings.json").write_text(json.dumps(RISKY), encoding="utf-8")
    monkeypatch.setattr(permissions, "DATA", home)
    assert permissions.settings().mode == "bypass" and not permissions.settings().untrusted


def test_programs_inside_the_project_are_never_used(sandbox, monkeypatch):
    name = "git.exe" if os.name == "nt" else "git"
    (sandbox / name).write_text("fake", encoding="utf-8")
    os.chmod(sandbox / name, 0o755)
    monkeypatch.setenv("PATH", str(sandbox))
    assert shutil.which("git") and secure_fs.find_program("git") is None


# ── Before the answer ──────────────────────────────────────────────

def test_a_file_left_broken_gets_one_reminder(sandbox):
    call = NS(id="c1", function=NS(name="write_file", arguments=json.dumps(
        {"file_path": "a.py", "content": "def f(:\n"})))

    def reply(content=None, calls=None):
        return NS(choices=[NS(message=NS(content=content, tool_calls=calls), finish_reason="stop")], usage=None)

    replies, seen = [reply(calls=[call]), reply("done"), reply("it is broken on purpose"), reply("next answer")], []

    def create(**kwargs):
        seen.append([m["content"] for m in kwargs["messages"]])
        return replies.pop(0)

    agent = main.Agent(client=NS(chat=NS(completions=NS(create=create))), log=False)
    answers = [e.content for e in agent.chat("write it") if e.type == "answer"]
    assert answers == ["it is broken on purpose"] and "a.py: line 1" in seen[2][-1]
    assert [e.content for e in agent.chat("something else") if e.type == "answer"] == ["next answer"]
