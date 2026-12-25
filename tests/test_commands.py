"""/init /model /resume /context /cost /doctor /export /security-review"""
import os
import time
from types import SimpleNamespace as NS

import pytest
from rich.console import Console

from ouro import cli, commands, main, permissions, review, session
from ouro.utils.config import Config


@pytest.fixture
def console():
    return Console(record=True, width=200)


def make_agent(create=None, models=()):
    client = NS(chat=NS(completions=NS(create=create or (lambda **kw: NS()))),
                models=NS(list=lambda: [NS(id=m) for m in models]))
    return main.Agent(client=client, log=False)


@pytest.fixture
def keep_model(monkeypatch):
    monkeypatch.setattr(Config, "MODEL_ID", "org/first")


def test_init_asks_for_the_notes_file(sandbox, console):
    text = commands.init(None, "mention Docker", console)
    assert "AGENTS.md" in text and "The user adds: mention Docker" in text
    permissions.set_mode("plan")
    assert commands.init(None, "", console) == ""


# ── /model ─────────────────────────────────────────────────────────

def test_switching_models(sandbox, console, keep_model):
    asked = []
    agent = make_agent(lambda **kw: asked.append(kw["model"]) or NS(), ["org/first", "org/second", "org/second-big"])
    commands.model(agent, "second", console)
    assert Config.MODEL_ID == "org/first" and "org/second-big" in console.export_text()
    commands.model(agent, "org/second", console)
    assert Config.MODEL_ID == "org/second" and asked == ["org/second"]


@pytest.mark.parametrize("error, shown", [
    ("Error code: 404 - not found", "doesn't have this model"), ("Error code: 401 key abc", "refused the API key"),
    ("Error code: 429", "too many requests")])
def test_a_model_that_doesnt_answer_is_not_used(sandbox, console, keep_model, error, shown):
    def create(**kwargs):
        raise RuntimeError(error)
    commands.model(make_agent(create), "org/other", console)
    assert Config.MODEL_ID == "org/first" and shown in console.export_text()


# ── /resume ────────────────────────────────────────────────────────

@pytest.fixture
def two_conversations(sandbox, monkeypatch, tmp_path_factory):
    monkeypatch.setattr(Config, "SESSION_DIR", str(tmp_path_factory.mktemp("s")))
    for n, text in enumerate(("fix the login", "write the docs")):
        session.new_conversation()
        session.save_conversation([{"role": "user", "content": text}, {"role": "assistant", "content": "ok"}])
        path = session._conversation_file()
        os.utime(path, (time.time() - 7200 + n * 60,) * 2)
    session.new_conversation()


def test_going_back_to_an_earlier_conversation(two_conversations, console):
    agent = make_agent()
    commands.resume(agent, "2", console)
    assert agent.memory.messages[1]["content"] == "fix the login"
    # It goes on in the same file, and the conversation under way isn't offered.
    session.save_conversation(agent.memory.messages[1:] + [{"role": "user", "content": "more"}])
    assert len(session.conversations()) == 2 and session.conversations()[0].requests == 2
    commands.resume(agent, "2", console)
    assert agent.memory.messages[1]["content"] == "fix the login"       # there is no second one to offer


def test_clear_deletes_only_the_conversation_under_way(two_conversations):
    session.save_conversation([{"role": "user", "content": "third"}])
    session.forget_conversation()
    assert [c.title for c in session.conversations()] == ["write the docs", "fix the login"]
    session.forget_conversation()
    assert len(session.conversations()) == 2


def test_conversations_from_older_versions_are_found(sandbox, monkeypatch, tmp_path_factory):
    folder = tmp_path_factory.mktemp("s")
    monkeypatch.setattr(Config, "SESSION_DIR", str(folder))
    (folder / f"{session.project_id()}.json").write_text('{"messages": [{"role": "user", "content": "old"}]}')
    assert session.load_conversation()[0]["content"] == "old"


def test_only_so_many_are_kept(sandbox, monkeypatch, tmp_path_factory):
    monkeypatch.setattr(Config, "SESSION_DIR", str(tmp_path_factory.mktemp("s")))
    monkeypatch.setattr(session, "MAX_CONVERSATIONS", 3)
    for n in range(5):
        session.new_conversation()
        session.save_conversation([{"role": "user", "content": str(n)}])
        os.utime(session._conversation_file(), (1000 + n,) * 2)
    assert len(session.conversations()) == 3


# ── The others ─────────────────────────────────────────────────────

def test_context_and_cost(sandbox, console):
    agent = make_agent()
    agent.memory.add_message("user", "hello " * 200)
    agent.session_usage.prompt_tokens = 12_345
    commands.context(agent, "", console)
    commands.cost(agent, "", console)
    text = console.export_text()
    assert "Your messages" in text and "Tool descriptions" in text and "12,345 tokens in" in text


def test_the_doctor_says_what_to_fix_and_never_shows_the_key(sandbox, console, monkeypatch, tmp_path):
    monkeypatch.setattr(commands, "DATA", tmp_path / "data")
    monkeypatch.setattr(Config, "OPENAI_API_KEY", "secret-key-value")

    def create(**kwargs):
        raise RuntimeError("Error code: 401 - bad key secret-key-value")
    found = commands.examine(make_agent(create).client)
    assert any(f.level == "problem" and "refused the API key" in f.text for f in found)
    assert "secret-key-value" not in str(found)
    monkeypatch.setattr(Config, "OPENAI_API_KEY", "")
    assert commands.doctor(None, "", console) == "problems"
    assert "build.nvidia.com" in console.export_text()


def test_export(sandbox, console):
    agent = make_agent()
    commands.export(agent, "", console)
    agent.memory.add_message("user", "look at it\n\n[Attached by the user with @]\n<file>lots of text</file>")
    agent.memory.add_tool_calls({"role": "assistant", "content": None, "tool_calls": [
        {"id": "1", "type": "function", "function": {"name": "read_file", "arguments": '{"file_path": "a.py"}'}}]})
    agent.memory.add_message("tool", "the whole file", tool_call_id="1")
    agent.memory.add_message("assistant", "It is fine.")
    commands.export(agent, "talk.md", console)
    text = (sandbox / "talk.md").read_text(encoding="utf-8")
    assert "look at it" in text and "`read_file`" in text and "It is fine." in text
    assert "lots of text" not in text and "the whole file" not in text
    (sandbox / "talk.md").write_text("mine", encoding="utf-8")
    commands.export(agent, "talk.md", console)
    commands.export(agent, "../talk.md", console)
    assert (sandbox / "talk.md").read_text(encoding="utf-8") == "mine" and not (sandbox.parent / "talk.md").exists()


def test_the_security_review_only_asks_for_security(sandbox, monkeypatch):
    asked = []
    monkeypatch.setattr(cli, "run_review", lambda focus: asked.append(focus))
    cli.review_in_conversation(None, "the login", security=True)
    assert review.SECURITY in asked[0] and "the login" in asked[0]


def test_every_command_is_in_the_help():
    with cli.console.capture() as out:
        cli.print_help()
    for command in cli.COMMANDS:
        assert command in out.get(), command
