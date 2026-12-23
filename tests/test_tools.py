import json

import pytest

from ouro import tool_registry
from ouro import main
from ouro.tools.edit import edit_file
from ouro.tools.todo import todo_write
from ouro.utils import file_state, todos
from ouro.tools.grep import grep_tool


def run(result: str) -> dict:
    return json.loads(result)


# ── edit_file ──────────────────────────────────────────────────────

def test_edit_replaces_unique_text_and_returns_diff(sandbox):
    (sandbox / "app.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    res = run(edit_file("app.py", "b = 2", "b = 3"))
    assert res["status"] == "success"
    assert (sandbox / "app.py").read_text(encoding="utf-8") == "a = 1\nb = 3\n"
    assert "-b = 2" in res["diff"] and "+b = 3" in res["diff"]


def test_edit_refuses_ambiguous_match(sandbox):
    (sandbox / "app.py").write_text("x\nx\n", encoding="utf-8")
    res = run(edit_file("app.py", "x", "y"))
    assert res["status"] == "failed" and "2 times" in res["error"]
    assert (sandbox / "app.py").read_text(encoding="utf-8") == "x\nx\n"


def test_edit_replace_all(sandbox):
    (sandbox / "app.py").write_text("x\nx\n", encoding="utf-8")
    res = run(edit_file("app.py", "x", "y", replace_all=True))
    assert res["replacements"] == 2
    assert (sandbox / "app.py").read_text(encoding="utf-8") == "y\ny\n"


def test_edit_missing_text_and_missing_file(sandbox):
    (sandbox / "app.py").write_text("hello\n", encoding="utf-8")
    assert "not found" in run(edit_file("app.py", "nope", "x"))["error"]
    assert "File not found" in run(edit_file("other.py", "a", "b"))["error"]


def test_edit_keeps_crlf_line_endings(sandbox):
    (sandbox / "win.py").write_bytes(b"line1\r\nline2\r\n")
    res = run(edit_file("win.py", "line1\nline2", "one\ntwo"))
    assert res["status"] == "success"
    assert (sandbox / "win.py").read_bytes() == b"one\r\ntwo\r\n"


def test_edit_blocks_protected_files(sandbox):
    (sandbox / ".env").write_text("KEY=fake\n", encoding="utf-8")
    assert "Security" in run(edit_file(".env", "fake", "x"))["error"]
    assert "Security" in run(edit_file("../outside.py", "a", "b"))["error"]


# ── grep_tool ──────────────────────────────────────────────────────

def test_grep_skips_protected_files(sandbox):
    (sandbox / ".env").write_text("FAKE_KEY=not-a-secret\n", encoding="utf-8")
    (sandbox / "ok.py").write_text("FAKE_KEY = None\n", encoding="utf-8")
    res = run(grep_tool("FAKE_KEY"))
    assert [m["file"] for m in res["matches"]] == ["ok.py"]


# ── approval gate ──────────────────────────────────────────────────

@pytest.fixture
def approver(monkeypatch):
    answers = []
    monkeypatch.setattr(tool_registry, "_approver", None)

    def use(answer):
        answers.append(answer)
        tool_registry.set_approver(lambda name, args: answer)
    return use


@pytest.mark.parametrize("tool", sorted(tool_registry.CONFIRM_TOOLS))
def test_risky_tools_refused_without_approver(sandbox, monkeypatch, tool):
    monkeypatch.setattr(tool_registry, "_approver", None)
    out = tool_registry.execute_tool_call(tool, {})
    assert "rejected" in out


def test_write_needs_approval(sandbox, approver):
    approver(False)
    tool_registry.execute_tool_call("write_file", {"file_path": "a.txt", "content": "x"})
    assert not (sandbox / "a.txt").exists()
    approver(True)
    tool_registry.execute_tool_call("write_file", {"file_path": "a.txt", "content": "x"})
    assert (sandbox / "a.txt").read_text() == "x"


def test_safe_tools_need_no_approval(sandbox, monkeypatch):
    monkeypatch.setattr(tool_registry, "_approver", None)
    (sandbox / "a.txt").write_text("hi", encoding="utf-8")
    out = json.loads(tool_registry.execute_tool_call("read_file", {"file_path": "a.txt"}))
    assert out["status"] == "success"


# ── Read before edit ───────────────────────────────────────────────

@pytest.fixture
def approve_all(monkeypatch):
    file_state.forget()
    monkeypatch.setattr(tool_registry, "_approver", lambda name, args: True)


def call(name, **args):
    return json.loads(tool_registry.execute_tool_call(name, args))


def test_an_unread_file_cant_be_edited(sandbox, approve_all, monkeypatch):
    (sandbox / "app.py").write_text("a = 1\n", encoding="utf-8")
    asked = []
    monkeypatch.setattr(tool_registry, "_approver", lambda name, args: asked.append(name) or True)
    res = call("edit_file", file_path="app.py", old_text="a = 1", new_text="a = 2")
    assert res["status"] == "failed" and "has not been read" in res["error"]
    assert asked == []                                  # nobody is asked to approve it
    assert (sandbox / "app.py").read_text(encoding="utf-8") == "a = 1\n"


def test_a_read_file_can_be_edited_again_and_again(sandbox, approve_all):
    (sandbox / "app.py").write_text("a = 1\nb = 1\n", encoding="utf-8")
    call("read_file", file_path="app.py", limit=1)           # any part counts
    assert call("edit_file", file_path="app.py", old_text="a = 1", new_text="a = 2")["status"] == "success"
    assert call("edit_file", file_path="app.py", old_text="b = 1", new_text="b = 2")["status"] == "success"
    assert call("write_file", file_path="app.py", content="c = 3\n")["status"] == "success"


def test_a_file_changed_since_reading_must_be_read_again(sandbox, approve_all):
    path = sandbox / "app.py"
    path.write_text("a = 1\n", encoding="utf-8")
    call("read_file", file_path="app.py")
    path.write_text("a = 1\nchanged = True\n", encoding="utf-8")      # by a command, or the user
    res = call("edit_file", file_path="app.py", old_text="a = 1", new_text="a = 2")
    assert res["status"] == "failed" and "changed since you last read it" in res["error"]
    call("read_file", file_path="app.py")
    assert call("edit_file", file_path="app.py", old_text="a = 1", new_text="a = 2")["status"] == "success"


def test_new_files_need_no_reading(sandbox, approve_all):
    assert call("write_file", file_path="new/module.py", content="x = 1\n")["status"] == "success"
    assert call("edit_file", file_path="new/module.py", old_text="x = 1", new_text="x = 2")["status"] == "success"


def test_a_new_conversation_forgets_what_was_read(sandbox, approve_all):
    (sandbox / "app.py").write_text("a = 1\n", encoding="utf-8")
    call("read_file", file_path="app.py")
    main.Agent(client=object(), log=False).clear_memory()
    assert "has not been read" in call("write_file", file_path="app.py", content="")["error"]


# ── To-do list ─────────────────────────────────────────────────────

def test_the_todo_list_is_replaced_and_shown():
    todos.clear()
    first = json.loads(todo_write([{"content": "Find the bug", "status": "in_progress"},
                                   {"content": "Fix it", "status": "pending"}]))
    assert first["status"] == "success" and "◉ Find the bug" in first["output"]
    assert "2 of 2 still open" in first["output"]
    todo_write([{"content": "Find the bug", "status": "completed"}, {"content": "Fix it", "status": "in_progress"}])
    assert todos.open_items() == ["Fix it"]


@pytest.mark.parametrize("bad", [
    "not a list",
    [{"content": "", "status": "pending"}],
    [{"content": "x", "status": "done"}],
    [{"content": "a", "status": "in_progress"}, {"content": "b", "status": "in_progress"}],
])
def test_a_bad_todo_list_is_refused(bad):
    todos.clear()
    res = json.loads(todo_write(bad))
    assert res["status"] == "failed" and "not saved" in res["output"]
    assert todos.items() == []


def test_the_todo_items_are_described_to_the_model():
    items = todo_write.schema["function"]["parameters"]["properties"]["todos"]["items"]
    assert items["properties"]["status"]["enum"] == ["pending", "in_progress", "completed"]
