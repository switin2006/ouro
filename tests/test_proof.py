"""Tests for proving bug fixes: what counts as a proof, and what doesn't."""
import json
import sys
from types import SimpleNamespace as NS

import pytest

from ouro import cli, main
from ouro.agents.worker import WorkerAgent
from ouro.session import Approvals
from ouro.tools.prove_fix import prove_fix
from ouro.utils import proof
from ouro.utils.config import Config

COMMAND = f'"{sys.executable}" check_test.py'
BUG, FIX = "def double(x):\n    return x * 3\n", "def double(x):\n    return x * 2 + 0\n"


@pytest.fixture(autouse=True)
def project(sandbox):
    proof.current.reset()
    (sandbox / "code.py").write_text(BUG)
    (sandbox / "check_test.py").write_text(
        "import runpy\nassert runpy.run_path('code.py')['double'](2) == 4, 'wrong result'\nprint('1 passed')\n")
    return sandbox


def prove(stage, command=COMMAND, test_files=("check_test.py",)):
    if stage == "after":
        return json.loads(prove_fix("after"))
    return json.loads(prove_fix("before", command, list(test_files)))


# ── What counts ────────────────────────────────────────────────────

def test_red_then_green_is_a_proof(project):
    red = prove("before")
    assert red["status"] == "success" and red["before"] == "AssertionError: wrong result"
    (project / "code.py").write_text(FIX)
    proof.current.note_change("code.py")
    green = prove("after")
    assert green["status"] == "success" and green["after"] == "1 passed" and green["changed"] == ["code.py"]
    assert proof.current.done


def test_the_model_is_told_which_tests_ran(project):
    """It once asked for all tests here and then claimed that they had passed."""
    prove("before")
    (project / "code.py").write_text(FIX)
    result = json.loads(prove_fix("after", "python -m pytest", ["check_test.py"]))
    assert f"Only this command ran: {COMMAND}" in result["output"]


def test_still_failing_is_no_proof(project):
    prove("before")
    assert "still fails" in prove("after")["error"]
    assert not proof.current.done


def test_changing_the_test_is_no_proof(project):
    prove("before")
    (project / "check_test.py").write_text("print('1 passed')\n")
    assert "changed since it failed" in prove("after")["error"]


def test_deleting_the_test_is_no_proof(project):
    prove("before")
    (project / "check_test.py").unlink()
    assert "changed since it failed" in prove("after")["error"]


def test_a_test_that_passes_first_is_no_proof(project):
    (project / "code.py").write_text(FIX)
    assert "passes" in prove("before")["error"]
    assert "no failing test" in prove("after")["error"]


def test_a_change_after_the_pass_needs_a_new_run(project):
    prove("before")
    (project / "code.py").write_text(FIX)
    prove("after")
    proof.current.note_change("code.py")
    assert not proof.current.done
    assert prove("after")["status"] == "success"


@pytest.mark.parametrize("command, files, problem", [
    ("no-such-program-here", ["check_test.py"], "didn't get to run"),
    (f'"{sys.executable}" missing.py', ["check_test.py"], "didn't get to run"),
    (f'"{sys.executable}" -m pytest -q -k nothing_matches check_test.py', ["check_test.py"], "didn't get to run"),
    (COMMAND + " | more", ["check_test.py"], "without pipes"),
    (COMMAND + "; exit 1", ["check_test.py"], "without pipes"),
    (COMMAND, ["missing_test.py"], "not found"),
    (COMMAND, ["../outside.py"], "not found"),
    (COMMAND, [], "Name the test files"),
    ("", ["check_test.py"], "Give the command"),
])
def test_failures_that_do_not_show_the_bug(command, files, problem):
    assert problem in prove("before", command, files)["error"]
    assert not proof.current.started


@pytest.mark.parametrize("path, expected", [
    ("tests/helper.py", True), ("test_cart.py", True), ("src/cart_test.go", True), ("cart.spec.ts", True),
    ("src/CartTest.java", True), ("a\\tests\\x.py", True),
    ("cart.py", False), ("latest.py", False), ("contest.py", False), ("src/Contest.java", False),
])
def test_recognizing_tests(path, expected):
    assert proof.is_test(path) is expected


@pytest.mark.parametrize("name, expected", [
    ("code.py", True), ("page.html", False), ("style.css", False), ("notes.md", False), ("check_test.py", False),
    ("new_file.py", False), ("../outside.py", False),
])
def test_what_is_held_back_for_a_test(project, name, expected):
    for existing in ("page.html", "style.css", "notes.md"):
        (project / existing).write_text("x")
    assert proof.needs_proof("edit_file", {"file_path": name}) is expected


# ── In the agent loop ──────────────────────────────────────────────

def reply(text=None, *calls):
    tools = [NS(id=f"c{i}", function=NS(name=n, arguments=json.dumps(a))) for i, (n, a) in enumerate(calls)]
    return NS(choices=[NS(message=NS(content=text, tool_calls=tools or None), finish_reason="stop")], usage=None)


EDIT = ("edit_file", {"file_path": "code.py", "old_text": "x * 3", "new_text": "x * 2 + 0"})
BEFORE = ("prove_fix", {"stage": "before", "command": COMMAND, "test_files": ["check_test.py"]})
AFTER = ("prove_fix", {"stage": "after"})


def run(monkeypatch, replies, persona="debugger", allow=lambda name, args: True):
    sent, replies = [], list(replies)

    def create(**kwargs):
        sent.append(kwargs["messages"])
        return replies.pop(0)

    monkeypatch.setattr("ouro.tool_registry._approver", allow)
    agent = main.Agent(client=NS(chat=NS(completions=NS(create=create))), log=False, persona=persona)
    events = list(agent.chat("fix it"))
    return events, sent


def test_the_fix_waits_for_a_failing_test(monkeypatch, project):
    events, sent = run(monkeypatch, [
        reply(None, EDIT), reply(None, BEFORE), reply(None, EDIT), reply(None, AFTER), reply("fixed")])
    results = [json.loads(e.content)["status"] for e in events if e.type == "tool_result"]
    assert results == ["held", "success", "success", "success"]
    assert proof.current.done and proof.current.changed == ["code.py"]
    assert "prove the bug first" in sent[1][-1]["content"]


def test_it_waits_only_once(monkeypatch, project):
    run(monkeypatch, [reply(None, EDIT), reply(None, EDIT), reply("not testable")])
    assert "x * 2" in (project / "code.py").read_text()


def test_other_personas_are_not_held_back(monkeypatch, project):
    run(monkeypatch, [reply(None, EDIT), reply("done")], persona="coder")
    assert "x * 2" in (project / "code.py").read_text()


def test_reminder_when_the_passing_run_is_missing(monkeypatch, project):
    events, sent = run(monkeypatch, [reply(None, BEFORE), reply(None, EDIT), reply("fixed!"),
                                     reply(None, AFTER), reply("proven")])
    assert "stage='after'" in sent[3][-1]["content"]
    assert [e.content for e in events if e.type == "answer"] == ["proven"]


def test_the_reminder_comes_only_once(monkeypatch, project):
    events, _ = run(monkeypatch, [reply(None, BEFORE), reply("gave up"), reply("not proven")])
    assert [e.content for e in events if e.type == "answer"] == ["not proven"]


def test_a_new_request_starts_without_the_old_proof(monkeypatch, project):
    prove("before")
    run(monkeypatch, [reply("hello")])
    assert not proof.current.started


def test_refusing_the_command_runs_nothing(monkeypatch, project):
    run(monkeypatch, [reply(None, BEFORE), reply("ok")], allow=lambda name, args: False)
    assert not proof.current.started


def test_without_the_tool_nothing_changes(monkeypatch, project):
    monkeypatch.setattr(Config, "DISABLED_TOOLS", frozenset({"prove_fix"}))
    _, sent = run(monkeypatch, [reply(None, EDIT), reply("done")])
    assert "prove_fix" not in sent[0][0]["content"]
    assert "x * 2" in (project / "code.py").read_text()


def test_workers_leave_the_proof_to_the_main_agent():
    worker = WorkerAgent(client=object(), log=False)
    assert not worker.proves


# ── In the terminal ────────────────────────────────────────────────

def test_one_approval_covers_both_runs(project):
    approvals = Approvals()
    args = {"stage": "before", "command": COMMAND}
    assert not approvals.allows("prove_fix", args)
    assert not approvals.allows("prove_fix", {"stage": "after"})
    prove("before")
    assert approvals.allows("prove_fix", {"stage": "after"})
    approvals.remember("bash_tool", {"command": COMMAND})
    assert approvals.allows("prove_fix", args)


def test_the_card_shows_both_runs(project):
    prove("before")
    (project / "code.py").write_text(FIX)
    with cli.console.capture() as out:
        cli.print_proof(prove_fix("after"))
    shown = out.get()
    assert "Proven" in shown and "wrong result" in shown and "1 passed" in shown
