"""Tests for the log viewer."""
import json
from types import SimpleNamespace

import pytest

from ouro import viewlog
from ouro.utils.config import Config


def event(kind, **data):
    return json.dumps({"t": 1, "event": kind, **data}) + "\n"


CALL = event("model_call", turn=1, seconds=1.5, prompt_tokens=1200, completion_tokens=30, cost=None, content=None,
             tool_calls=[{"id": "c1", "name": "bash_tool", "arguments": json.dumps({"command": "ls\npwd"})}])
RESULT = event("tool_result", turn=1, id="c1", name="bash_tool", args={}, seconds=0.2,
               content="[red]not markup[/red] \x1b[2J\n" + "\n".join(f"line {n}" for n in range(40)))
DONE = event("request_done", model_calls=1, tool_calls=1, prompt_tokens=1200, completion_tokens=30,
             cost=None, seconds=3)


@pytest.fixture
def logs(tmp_path, monkeypatch):
    monkeypatch.setattr(viewlog, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(Config, "RUN_LOG_DIR", str(tmp_path / "runs"))
    folder = tmp_path / "results" / "my-run" / "wordy" / "1" / "log"
    folder.mkdir(parents=True)
    (folder / "a.jsonl").write_text(event("request", content="Fix it") + CALL + RESULT + DONE, encoding="utf-8")
    (folder.parent / "patch.diff").write_text("+new line\n", encoding="utf-8")
    (tmp_path / "results" / "my-run" / "results.jsonl").write_text(
        json.dumps({"task": "wordy", "attempt": 1, "outcome": "tests_failed"}) + "\n", encoding="utf-8")
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / "session-main.jsonl").write_text(event("request", content="hello"), encoding="utf-8")
    return viewlog.find_logs()


def options(**kw):
    return SimpleNamespace(**{"full": False, "follow": False, "patch": False, "tests": False, **kw})


def test_finds_sessions_and_benchmark_attempts(logs):
    assert {x["kind"] for x in logs} == {"session", "benchmark"}


@pytest.mark.parametrize("what", ["wordy", "my-run", "my-"])
def test_select_by_name(logs, what):
    assert [x["task"] for x in viewlog.select(logs, what)] == ["wordy"]


def test_select_by_number_and_latest(logs):
    assert viewlog.select(logs, "2") == [logs[1]]
    assert viewlog.select(logs, "latest") == [logs[0]]
    assert viewlog.select(logs, "99") == []


def test_shows_calls_results_grade_and_patch(logs):
    with viewlog.console.capture() as out:
        viewlog.show(viewlog.select(logs, "wordy")[0], options(patch=True))
    text = out.get()
    for expected in ("Fix it", "bash_tool", "pwd", "line 0", "tests_failed", "new line", "more lines"):
        assert expected in text
    assert "line 39" not in text


def test_log_text_is_shown_literally(logs):
    with viewlog.console.capture() as out:
        viewlog.show(viewlog.select(logs, "wordy")[0], options(full=True))
    text = out.get()
    assert "[red]not markup[/red]" in text      # not treated as colour markup
    assert "\x1b[2J" not in text                # can't clear or control the terminal
    assert "line 39" in text


def test_half_written_line_waits_for_the_next_read(tmp_path):
    path = tmp_path / "x.jsonl"
    path.write_text(DONE + CALL[:20], encoding="utf-8")
    events, position = viewlog.read_events(path)
    assert [e["event"] for e in events] == ["request_done"]
    with open(path, "a", encoding="utf-8", newline="") as f:
        f.write(CALL[20:])
    events, _ = viewlog.read_events(path, position)
    assert [e["event"] for e in events] == ["model_call"]


def test_follow_shows_new_steps_and_ends_with_the_attempt(logs, monkeypatch):
    log = viewlog.select(logs, "wordy")[0]
    log["path"].write_text(event("request", content="Fix it"), encoding="utf-8")
    events, position = viewlog.read_events(log["path"])
    pending = [CALL, RESULT, DONE]

    def write_next(seconds):
        with open(log["path"], "a", encoding="utf-8") as f:
            f.write(pending.pop(0))

    monkeypatch.setattr(viewlog.time, "sleep", write_next)
    with viewlog.console.capture() as out:
        viewlog.follow(log, position, events, full=False)
    assert "bash_tool" in out.get() and not pending
