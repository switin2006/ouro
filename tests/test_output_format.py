"""ouro -p "task" --output-format json"""
import json

import pytest

from ouro import cli
from ouro.session import UndoHistory
from ouro.utils.config import AgentEvent


@pytest.fixture
def run(sandbox, monkeypatch, capsys):
    monkeypatch.setattr(cli, "undo_history", UndoHistory())
    monkeypatch.setattr(cli, "console", cli.console)

    def once(work, format="json", **options):
        class Fake:
            memory = type("M", (), {"messages": [None], "summary": "", "summarized": 0})()

            def chat(self, text):
                yield from work()
                yield AgentEvent("stats", {"model_calls": 1, "tool_calls": 0, "prompt_tokens": 5, "completion_tokens": 1})
        monkeypatch.setattr(cli, "Agent", lambda stream: Fake())
        code = cli.run_once("task", **{"allow_all": False, "resume": False, "output": format, **options})
        return code, [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    return once


def test_one_object_with_everything(run, sandbox):
    def work():
        from ouro.tool_registry import execute_tool_call
        execute_tool_call("write_file", {"file_path": "a.txt", "content": "x"})
        yield AgentEvent("answer", "Fertig ✓")
    code, printed = run(work, allow_all=True)
    assert code == 0 and len(printed) == 1
    result = printed[0]
    assert (result["type"], result["status"], result["exit_code"]) == ("result", "done", 0)
    assert result["answer"] == "Fertig ✓" and result["files_changed"] == ["a.txt"] and result["proof"] is None
    assert result["usage"]["prompt_tokens"] == 5 and result["error"] is None


def test_a_refused_change(run):
    def work():
        from ouro.tool_registry import execute_tool_call
        execute_tool_call("write_file", {"file_path": "a.txt", "content": "x"})
        yield AgentEvent("answer", "I could not write it")
    code, [result] = run(work)
    assert code == 1 and result["status"] == "refused" and result["refused"] == ["write_file"]
    assert result["files_changed"] == []


def test_each_step_on_its_own_line(run):
    def work():
        yield AgentEvent("text", "Look")
        yield AgentEvent("tool_call", "", "read_file", "1", {"file_path": "a"})
        yield AgentEvent("tool_result", '{"status": "success", "output": "text"}', "read_file", "1", {})
        yield AgentEvent("error", "the network is down")
    code, printed = run(work, "stream-json")
    assert [p["type"] for p in printed] == ["text", "tool_call", "tool_result", "error", "result"]
    assert printed[1]["args"] == {"file_path": "a"} and printed[2]["result"] == "text"
    assert code == 1 and printed[-1]["status"] == "failed" and printed[-1]["error"] == "the network is down"


def test_a_missing_key_is_an_object_too(run, monkeypatch, capsys):
    def broken(stream):
        raise ValueError("No API key found")
    monkeypatch.setattr(cli, "Agent", broken)
    assert cli.run_once("task", allow_all=False, resume=False, output="json") == 1
    assert "No API key" in json.loads(capsys.readouterr().out)["error"]
