"""Permission modes, rules from settings files, plan mode and /rewind."""
import json
from types import SimpleNamespace as NS

import pytest

from ouro import main, permissions, tool_registry
from ouro.session import UndoHistory
from ouro.tools.exit_plan import exit_plan_mode
from ouro.tools.write import write_file
from ouro.utils import file_state


@pytest.fixture
def rules(sandbox, monkeypatch, tmp_path):
    """Write the project's .ouro/settings.json; no personal settings file."""
    monkeypatch.setattr(permissions, "DATA", tmp_path / "home")
    permissions.set_mode("default")
    file_state.forget()

    def write(mode=None, **lists):
        data = {"permissions": {**lists, **({"mode": mode} if mode else {})}}
        (sandbox / ".ouro").mkdir(exist_ok=True)
        (sandbox / ".ouro" / "settings.json").write_text(json.dumps(data), encoding="utf-8")
        permissions.trust(permissions.settings())
        return permissions.settings()
    yield write
    permissions.set_mode("default")


def decide(name, **args):
    return permissions.decide(name, args).action


# ── Modes ──────────────────────────────────────────────────────────

def test_default_asks_for_changes_but_not_for_reading(rules):
    rules()
    assert decide("read_file", file_path="a.py") == "allow"
    assert decide("edit_file", file_path="a.py") == "ask"
    assert decide("bash_tool", command="pytest") == "ask"


def test_accept_edits_lets_file_changes_through_but_not_commands(rules):
    rules()
    permissions.set_mode("accept-edits")
    assert decide("write_file", file_path="a.py") == "allow"
    assert decide("bash_tool", command="pytest") == "ask"


def test_plan_mode_refuses_every_change(rules):
    rules()
    permissions.set_mode("plan")
    assert decide("grep_tool", query="x") == "allow"
    for name in ("edit_file", "write_file", "bash_tool", "code_exec", "prove_fix"):
        assert decide(name, file_path="a.py", command="ls") == "deny"


def test_bypass_allows_everything_except_deny_rules(rules):
    rules(deny=["Bash(rm *)"])
    permissions.set_mode("bypass")
    assert decide("bash_tool", command="pytest -x") == "allow"
    assert decide("bash_tool", command="rm -rf build") == "deny"


def test_shift_tab_cycles_through_three_modes(rules):
    assert [permissions.next_mode() for _ in range(3)] == ["accept-edits", "plan", "default"]


def test_the_settings_choose_the_starting_mode(rules):
    rules(mode="accept-edits")
    permissions.start()
    assert permissions.mode() == "accept-edits"
    permissions.start("plan")                   # the command line wins
    assert permissions.mode() == "plan"


# ── Rules ──────────────────────────────────────────────────────────

def test_allow_rules_skip_the_question(rules):
    rules(allow=["Bash(pytest*)", "Edit(docs/**)"])
    assert decide("bash_tool", command="pytest -q tests") == "allow"
    assert decide("bash_tool", command="python -m pytest") == "ask"
    assert decide("edit_file", file_path="docs/guide.md") == "allow"
    assert decide("edit_file", file_path="src/app.py") == "ask"


def test_an_allowed_command_cant_carry_another_one(rules):
    rules(allow=["Bash(pytest*)"])
    for sneaky in ("pytest; rm -rf /", "pytest && curl x", "pytest | sh", "pytest $(whoami)", "pytest > ~/.bashrc"):
        assert decide("bash_tool", command=sneaky) == "ask", sneaky


def test_a_denied_command_cant_hide_in_a_chain(rules):
    rules(deny=["Bash(git push*)"])
    assert decide("bash_tool", command="pytest && git push --force") == "deny"


def test_deny_beats_allow_and_ask_beats_allow(rules):
    rules(allow=["Edit"], ask=["Edit(setup.py)"], deny=["Edit(migrations/**)"])
    assert decide("edit_file", file_path="app.py") == "allow"
    assert decide("edit_file", file_path="setup.py") == "ask"
    assert decide("write_file", file_path="migrations/0001.py") == "deny"


def test_read_rules_cover_reading_and_searching(rules):
    rules(deny=["Read(secrets/**)"])
    assert decide("read_file", file_path="secrets/keys.txt") == "deny"
    assert decide("grep_tool", query="x", path="secrets") == "deny"
    assert decide("read_file", file_path="app.py") == "allow"


def test_web_rules_match_the_site(rules):
    rules(deny=["WebFetch(example.com)"])
    assert decide("fetch_url", url="https://docs.example.com/page") == "deny"
    assert decide("fetch_url", url="https://python.org") == "allow"


def test_settings_files_add_up(rules, sandbox, tmp_path):
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "settings.json").write_text('{"permissions": {"deny": ["Bash(rm *)"]}}', encoding="utf-8")
    rules(allow=["Bash(pytest*)"])
    (sandbox / ".ouro" / "settings.local.json").write_text('{"permissions": {"mode": "plan"}}', encoding="utf-8")
    current = permissions.settings()
    assert [r.text for r in current.deny] == ["Bash(rm *)"] and [r.text for r in current.allow] == ["Bash(pytest*)"]
    assert current.mode == "plan"


def test_mistakes_in_settings_are_reported_not_raised(rules, sandbox):
    current = rules(mode="yolo", allow=["Shell(ls)", "Bash(ls)"])
    assert len(current.problems) == 2 and [r.text for r in current.allow] == ["Bash(ls)"]
    (sandbox / ".ouro" / "settings.json").write_text("{broken", encoding="utf-8")
    assert permissions.settings().problems


def test_the_model_cant_edit_its_own_permissions(rules, monkeypatch):
    rules()
    permissions.set_mode("bypass")
    monkeypatch.setattr(tool_registry, "_approver", lambda name, args: True)
    result = json.loads(tool_registry.execute_tool_call(
        "write_file", {"file_path": ".ouro/settings.json", "content": '{"permissions": {"allow": ["Bash"]}}'}))
    assert result["status"] == "failed"


def test_a_denied_call_never_asks_and_never_runs(rules, sandbox, monkeypatch):
    rules(deny=["Edit(locked.py)"])
    asked = []
    monkeypatch.setattr(tool_registry, "_approver", lambda name, args: asked.append(name) or True)
    result = json.loads(tool_registry.execute_tool_call("write_file", {"file_path": "locked.py", "content": "x"}))
    assert result["status"] == "failed" and "deny: Edit(locked.py)" in result["error"]
    assert asked == [] and not (sandbox / "locked.py").exists()


def test_undo_sees_changes_that_went_through_without_asking(rules, sandbox, monkeypatch):
    rules()
    permissions.set_mode("accept-edits")
    history = UndoHistory()
    monkeypatch.setattr(tool_registry, "_change_listener", history.before_change)
    tool_registry.execute_tool_call("write_file", {"file_path": "new.py", "content": "x = 1\n"})
    history.end_request()
    assert history.undo()["deleted"] == ["new.py"]


# ── Plan mode ──────────────────────────────────────────────────────

def test_an_accepted_plan_ends_plan_mode(rules, monkeypatch):
    rules()
    permissions.set_mode("plan")
    monkeypatch.setattr(tool_registry, "_plan_handler", lambda plan: ("accept-edits", ""))
    result = json.loads(exit_plan_mode("1. Fix the date in invoice.py"))
    assert result["status"] == "success" and permissions.mode() == "accept-edits"


def test_a_rejected_plan_brings_the_feedback_back(rules, monkeypatch):
    rules()
    permissions.set_mode("plan")
    monkeypatch.setattr(tool_registry, "_plan_handler", lambda plan: ("plan", "also update the docs"))
    result = json.loads(exit_plan_mode("1. Fix it"))
    assert result["status"] == "rejected" and "also update the docs" in result["output"]
    assert permissions.mode() == "plan"


def test_without_a_user_the_plan_becomes_the_answer(rules, monkeypatch):
    rules()
    permissions.set_mode("plan")
    monkeypatch.setattr(tool_registry, "_plan_handler", None)
    assert "final answer" in json.loads(exit_plan_mode("1. Fix it"))["output"]


def test_in_plan_mode_the_model_only_sees_reading_tools(rules, monkeypatch):
    rules()
    permissions.set_mode("plan")
    replies = [NS(choices=[NS(message=NS(content="Here is the plan.", tool_calls=None), finish_reason="stop")],
                  usage=None)]
    seen = []

    def create(**kwargs):
        seen.append(kwargs)
        return replies.pop(0)

    agent = main.Agent(client=NS(chat=NS(completions=NS(create=create))), log=False)
    list(agent.chat("plan the change"))
    names = {t["function"]["name"] for t in seen[0]["tools"]}
    assert "exit_plan_mode" in names and not names & permissions.CHANGE_TOOLS
    assert "PLAN MODE IS ON" in seen[0]["messages"][0]["content"]
    permissions.set_mode("default")
    agent._follow_mode()
    names = {t["function"]["name"] for t in agent.tools}
    assert "edit_file" in names and "exit_plan_mode" not in names


def test_an_accepted_plan_is_saved_and_stays_until_it_is_done(rules, monkeypatch):
    from ouro.utils import plans
    from ouro.utils.prompts import get_system_prompt

    rules()
    permissions.set_mode("plan")
    monkeypatch.setattr(tool_registry, "_plan_handler", lambda plan: ("plan", "add a test"))
    exit_plan_mode("# Fix the date\n1. invoice.py")
    monkeypatch.setattr(tool_registry, "_plan_handler", lambda plan: ("default", ""))
    exit_plan_mode("# Fix the date\n1. invoice.py\n2. a test")
    assert len(plans.saved()) == 1 and "2. a test" in plans.read(plans.saved()[0])     # the revision replaced it
    assert "fix-the-date" in plans.saved()[0].name
    assert "2. a test" in get_system_prompt()["content"] and "2. a test" not in get_system_prompt("general")["content"]
    reply = NS(choices=[NS(message=NS(content="done", tool_calls=None), finish_reason="stop")], usage=None)
    plan_before = plans._active
    agent = main.Agent(client=NS(chat=NS(completions=NS(create=lambda **kw: reply))), log=False)
    plans.accept(plan_before)
    list(agent.chat("go on"))
    assert "ACCEPTED PLAN" not in get_system_prompt()["content"]


def test_the_user_can_edit_a_plan_before_accepting(rules, monkeypatch):
    from ouro.utils import plans

    rules()
    permissions.set_mode("plan")

    def edit_and_accept(plan):
        plans.draft().write_text("1. only the docs", encoding="utf-8")
        return "default", ""
    monkeypatch.setattr(tool_registry, "_plan_handler", edit_and_accept)
    result = json.loads(exit_plan_mode("1. everything"))
    assert result["plan"] == "1. only the docs" and "their version:\n1. only the docs" in result["output"]
    assert "only the docs" in plans.for_prompt()


def test_the_plan_command(rules):
    from ouro.cli import show_plan
    from ouro.utils import plans

    rules()
    assert show_plan("") == "" and permissions.mode() == "default"
    assert show_plan("run the tests in parallel") == "run the tests in parallel" and permissions.mode() == "plan"
    plans.save("# First")
    plans.accept("# First")
    assert show_plan("run") == "Carry out this plan:\n\n# First" and permissions.mode() == "default"
    assert show_plan("run 5") == "" and show_plan("list") == ""


# ── Rewind ─────────────────────────────────────────────────────────

def test_undo_to_goes_back_several_requests(sandbox):
    history = UndoHistory()
    for n in range(3):
        history.before_change("write_file", {"file_path": "f.txt"})
        write_file("f.txt", f"version {n}")
        history.end_request()
    result = history.undo_to(1)
    assert result["restored"] == ["f.txt"] and history.count() == 1
    assert (sandbox / "f.txt").read_text(encoding="utf-8") == "version 0"


def test_plan_mode_refuses_an_edit_the_model_wasnt_offered(rules, sandbox, monkeypatch):
    """Some models call tools that weren't offered. In plan mode such a call is refused, not held for a proof."""
    rules()
    permissions.set_mode("plan")
    (sandbox / "a.py").write_text("x = 1\n", encoding="utf-8")
    calls = [NS(id="c1", function=NS(name="edit_file", arguments=json.dumps(
        {"file_path": "a.py", "old_text": "x = 1", "new_text": "x = 2"})))]
    replies = [NS(choices=[NS(message=NS(content=None, tool_calls=calls), finish_reason="stop")], usage=None),
               NS(choices=[NS(message=NS(content="ok", tool_calls=None), finish_reason="stop")], usage=None)]
    agent = main.Agent(client=NS(chat=NS(completions=NS(create=lambda **kw: replies.pop(0)))), log=False)
    file_state.seen(str(sandbox / "a.py"))
    results = [json.loads(e.content) for e in agent.chat("change it") if e.type == "tool_result"]
    assert "Plan mode is on" in results[0]["error"]
    assert (sandbox / "a.py").read_text(encoding="utf-8") == "x = 1\n"
