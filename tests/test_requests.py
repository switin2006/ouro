"""Tests for running requests from the terminal: Ctrl+C, --continue, -p and AGENTS.md."""
import asyncio
import signal
import sys
import threading
import time
from types import SimpleNamespace as NS

import pytest

from ouro import cli, main
from ouro.session import forget_conversation, load_conversation, save_conversation
from ouro.utils import prompts
from ouro.utils.config import Config


def says(text):
    return [NS(choices=[NS(delta=NS(content=text, tool_calls=None), finish_reason="stop")], usage=None)]


def calls(name, arguments):
    tool = NS(index=0, id="call1", function=NS(name=name, arguments=arguments))
    return [NS(choices=[NS(delta=NS(content="Let me do that.", tool_calls=[tool]), finish_reason="tool_calls")],
               usage=None)]


@pytest.fixture
def model(sandbox, monkeypatch):
    """Set the model's replies; returns the list of conversations it was sent."""
    sent = []

    def use(*replies):
        replies = list(replies)

        def create(**kwargs):
            sent.append([dict(m) for m in kwargs["messages"]])
            reply = replies.pop(0)
            return iter(reply() if callable(reply) else reply)

        monkeypatch.setattr("ouro.agents.core.make_client",
                            lambda *a: NS(chat=NS(completions=NS(create=create))))
        return sent

    monkeypatch.setattr(Config, "SESSION_DIR", str(sandbox.parent / (sandbox.name + "-sessions")))
    monkeypatch.setattr(cli, "console", cli.console)        # run_once replaces it
    monkeypatch.setattr(cli, "approvals", cli.Approvals())
    monkeypatch.setattr(cli, "undo_history", cli.UndoHistory())
    monkeypatch.setattr(sys, "stdin", None)                 # nobody to ask
    return use


def once(task, allow_all=False, resume=False):
    return cli.run_once(task, "coder", allow_all=allow_all, resume=resume)


def press_ctrl_c(after):
    threading.Timer(after, lambda: signal.raise_signal(signal.SIGINT)).start()


# ── One task: ouro -p ──────────────────────────────────────────────

def test_only_the_answer_goes_to_standard_output(model, capsys):
    model(says("It is a **demo**."))
    assert once("what is this?") == 0
    assert capsys.readouterr().out == "It is a **demo**.\n"


def test_changes_are_refused_without_yes(model, sandbox, capsys):
    model(calls("write_file", '{"file_path": "a.txt", "content": "hi"}'), says("could not"))
    assert once("write a file") == 1
    assert not (sandbox / "a.txt").exists()
    assert "--yes" in capsys.readouterr().err


def test_yes_allows_changes(model, sandbox):
    model(calls("write_file", '{"file_path": "a.txt", "content": "hi"}'), says("done"))
    assert once("write a file", allow_all=True) == 0
    assert (sandbox / "a.txt").read_text() == "hi"


def test_a_failing_model_gives_an_error_code(model, capsys):
    def fail():
        raise RuntimeError("401 bad key")
    model(fail)
    assert once("hi") == 1
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("argv", [["--yes"], ["-p", " "]])
def test_bad_options(monkeypatch, argv):
    monkeypatch.setattr(sys, "argv", ["ouro", *argv])
    with pytest.raises(SystemExit) as error:
        cli.parse_args()
    assert error.value.code == 2


# ── Ctrl+C ─────────────────────────────────────────────────────────

def test_ctrl_c_stops_waiting_for_the_model_and_the_conversation_goes_on(model):
    """Inside asyncio, as in a real session, where Ctrl+C used to be ignored."""
    release = threading.Event()

    def hang():
        release.wait(20)
        return says("late")

    sent = model(hang, says("here"))

    async def session():
        agent = main.Agent(stream=True)
        press_ctrl_c(0.5)
        start = time.time()
        assert cli.run_request(agent, "first", "cyan") is False
        assert time.time() - start < 5
        assert cli.run_request(agent, "second", "cyan") is True

    asyncio.run(session())
    release.set()
    assert [m["role"] for m in sent[1]] == ["system", "user", "assistant", "user"]


def test_ctrl_c_stops_a_command(model, sandbox):
    model(calls("bash_tool", '{"command": "python -c \\"import time; time.sleep(30)\\""}'))
    press_ctrl_c(1.5)
    start = time.time()
    assert once("run it", allow_all=True) == 130
    assert time.time() - start < 12


def test_ctrl_c_at_the_approval_question_stops_the_request(model, monkeypatch):
    def interrupted(*args):
        raise KeyboardInterrupt
    model(calls("bash_tool", '{"command": "echo hi"}'))
    agent = main.Agent(stream=True)
    monkeypatch.setattr(cli, "approve_tool_call", interrupted)
    assert cli.run_request(agent, "run it", "cyan") is False
    assert [m["role"] for m in agent.memory.messages[1:]] == ["user", "assistant", "tool", "assistant"]


# ── ouro --continue ────────────────────────────────────────────────

def test_continue_sends_the_earlier_conversation(model):
    sent = model(says("Hello Sam"), says("Sam"))
    once("I am Sam")
    once("who am I?", resume=True)
    assert [m["content"] for m in sent[1][1:]] == ["I am Sam", "Hello Sam", "who am I?"]


def test_without_continue_it_starts_fresh(model):
    sent = model(says("one"), says("two"))
    once("first")
    once("second")
    assert len(sent[1]) == 2


def test_each_project_has_its_own_conversation(model, sandbox, monkeypatch):
    save_conversation([{"role": "user", "content": "here"}])
    other = sandbox / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    assert load_conversation() == []
    monkeypatch.chdir(sandbox)
    assert load_conversation()[0]["content"] == "here"
    forget_conversation()
    assert load_conversation() == []


@pytest.mark.parametrize("content", ["", "{", "[]", '{"messages": 3}', '{"messages": ["x"]}'])
def test_a_damaged_conversation_is_ignored(model, content):
    from ouro import session
    save_conversation([])
    session._conversation_file().write_text(content)
    assert load_conversation() == []


# ── AGENTS.md ──────────────────────────────────────────────────────

def test_project_notes_reach_the_model_and_changes_are_noticed(model, sandbox):
    sent = model(says("ok"), says("ok"))
    agent = main.Agent(stream=True)
    cli.run_request(agent, "one", "cyan")
    (sandbox / "AGENTS.md").write_text("Use tabs.")
    cli.run_request(agent, "two", "cyan")
    assert "Use tabs." not in sent[0][0]["content"]
    assert "Use tabs." in sent[1][0]["content"]


def test_long_notes_are_cut(sandbox):
    (sandbox / "AGENTS.md").write_text("x" * 50_000)
    assert len(prompts.project_notes()) < prompts.MAX_NOTES_CHARS + 100


def test_a_long_live_reply_shows_its_end():
    with cli.console.capture() as out:
        cli.console.print(cli.LiveReply("\n\n".join(f"line {i}" for i in range(300)), "cyan"))
    assert "line 299" in out.get() and "line 0 " not in out.get()
