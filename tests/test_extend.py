"""The user's own commands, skills and subagents."""
import json
import os
from types import SimpleNamespace as NS

import pytest
from rich.console import Console

from ouro import cli, commands, main
from ouro.agents.worker import WorkerAgent
from ouro.tools.spawn_agent import spawn_agent
from ouro.tools.use_skill import use_skill
from ouro.utils import extend
from ouro.utils.prompts import get_system_prompt


@pytest.fixture
def add(sandbox):
    def write(path, text, personal=False):
        file = (extend.DATA if personal else sandbox / ".ouro") / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        return file
    return write


def make(kind, **options):
    return kind(client=NS(chat=NS(completions=NS(create=lambda **kw: None))), log=False, **options)


def names(agent):
    return {t["function"]["name"] for t in agent.tools}


# ── Reading the files ──────────────────────────────────────────────

@pytest.mark.parametrize("raw, settings, text", [
    ("just text", {}, "just text"),
    ("---\ndescription: \"Find bugs\"\ntype: general\n---\n\nDo it.", {"description": "Find bugs", "type": "general"}, "Do it."),
    ("\ufeff---\r\ndescription: >\r\n  two\r\n  lines\r\n---\r\nText", {"description": "two lines"}, "Text"),
    ("---\nnever closed", {}, "---\nnever closed"), ("", {}, "")])
def test_the_settings_at_the_top(raw, settings, text):
    assert extend.parse(raw) == (settings, text)


def test_what_is_typed_goes_into_the_command():
    assert extend.fill_in("Fix $1 in $2.", "12 app.py") == "Fix 12 in app.py."
    assert extend.fill_in("Fix $ARGUMENTS now", "a $1 b") == "Fix a $1 b now"
    assert extend.fill_in("Fix $1$2", "") == "Fix "
    assert extend.fill_in("Fix it", "today") == "Fix it\n\ntoday"
    assert extend.fill_in("It costs $15", "") == "It costs $15"


def test_personal_files_win_and_mistakes_are_reported(add):
    add("commands/go.md", "from the project")
    add("commands/go.md", "mine", personal=True)
    add("commands/bad name.md", "x")
    add("commands/empty.md", " ")
    add("agents/vague.md", "no description")
    add("agents/odd.md", "---\ndescription: x\ntype: root\n---\nx")
    found, problems = extend.find("commands")
    assert list(found) == ["go"] and found["go"].text == "mine" and len(problems) == 2
    assert extend.find("agents")[0] == {} and len(extend.find("agents")[1]) == 2


def test_a_link_out_of_the_project_is_not_read(add, sandbox, tmp_path_factory):
    secret = tmp_path_factory.mktemp("other") / "secret.md"
    secret.write_text("secret")
    (sandbox / ".ouro" / "commands").mkdir(parents=True)
    try:
        os.symlink(secret, sandbox / ".ouro" / "commands" / "x.md")
    except OSError:
        pytest.skip("links need extra rights here")
    assert extend.find("commands")[0] == {}


# ── Commands ───────────────────────────────────────────────────────

def test_expanding_a_line(add):
    add("commands/fix-issue.md", "Fix issue $1.")
    add("skills/release/SKILL.md", "---\ndescription: Release it\n---\nSteps")
    assert extend.expand("/fix-issue 12") == "Fix issue 12."
    assert "'release'" in extend.expand("/release now") and extend.expand("/release now").endswith("now")
    assert extend.expand("/nothing") is None and extend.expand("fix it") is None and extend.expand("/usr/bin is odd") is None


def test_a_command_works_with_p(add, monkeypatch):
    add("commands/hi.md", "Say hi to $1")
    sent = []
    monkeypatch.setattr(cli, "Agent", lambda stream: NS())
    monkeypatch.setattr(cli, "run_request", lambda agent, text, *a, **kw: sent.append(text) or True)
    monkeypatch.setattr(cli, "console", cli.console)
    assert cli.run_once("/hi Sam", allow_all=False, resume=False) == 0
    assert sent == ["Say hi to Sam"]


def test_the_lists_say_what_is_there(add):
    add("commands/review.md", "mine")
    add("commands/go.md", "---\ndescription: Go on\n---\nx")
    console = Console(record=True, width=200)
    commands.HANDLERS["/commands"](None, "", console)
    commands.HANDLERS["/skills"](None, "", console)
    commands.HANDLERS["/hooks"](None, "", console)
    text = console.export_text()
    assert "/go  Go on" in text and "not used" in text and "No skills yet" in text and "No hooks yet" in text


# ── Skills ─────────────────────────────────────────────────────────

def test_the_model_sees_a_skill_and_can_read_it(add, sandbox):
    assert "use_skill" not in names(make(main.Agent)) and "SKILLS" not in get_system_prompt()["content"]
    add("skills/release/SKILL.md", "---\ndescription: How to release\n---\nRead steps.md first.")
    add("skills/release/steps.md", "1. tag")
    agent = make(main.Agent)
    assert "use_skill" in names(agent) and "release: How to release" in agent.system_prompt["content"]
    result = json.loads(use_skill("release"))
    assert "Read steps.md first." in result["output"] and "steps.md" in result["output"].split("Other files")[1]
    assert json.loads(use_skill("release", "steps.md"))["output"] == "1. tag"
    (sandbox / "private.txt").write_text("private")
    assert json.loads(use_skill("release", "../../../private.txt"))["status"] == "failed"
    assert "release" in json.loads(use_skill("other"))["error"]


# ── Subagents ──────────────────────────────────────────────────────

def test_a_subagent_of_the_user(add):
    add("agents/sql.md", "---\ndescription: Finds slow queries\n---\nLook only at SQL.")
    add("agents/writer.md", "---\ndescription: Writes docs\ntype: general\n---\nWrite docs.")
    assert "sql: Finds slow queries" in get_system_prompt()["content"]
    reader, writer = make(WorkerAgent, agent_type="sql"), make(WorkerAgent, agent_type="writer")
    assert "Look only at SQL." in reader.system_prompt["content"] and "edit_file" not in names(reader)
    assert "edit_file" in names(writer) and "spawn_agent" not in names(writer)
    assert "sql" in json.loads(spawn_agent("x", "nobody"))["error"]


def test_a_file_cannot_change_the_built_in_types(add):
    add("agents/explore.md", "---\ndescription: x\ntype: general\n---\nChange everything.")
    worker = make(WorkerAgent, agent_type="explore")
    assert "edit_file" not in names(worker) and "Change everything" not in worker.system_prompt["content"]
