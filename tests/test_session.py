"""Tests for /undo and "always allow"."""
import json

import pytest

from ouro import cli
from ouro.session import Approvals, UndoHistory
from ouro.tools.edit import edit_file
from ouro.tools.write import write_file


def run(history, tool, **args):
    """What the terminal does for an approved call."""
    history.before_change(tool.__name__, args)
    assert json.loads(tool(**args))["status"] == "success"


# ── /undo ──────────────────────────────────────────────────────────

def test_undo_restores_edits_and_removes_new_files(sandbox):
    original = b"a = 1\r\nb = 2\r\n"
    (sandbox / "old.py").write_bytes(original)
    h = UndoHistory()
    run(h, edit_file, file_path="old.py", old_text="a = 1", new_text="a = 10")
    run(h, edit_file, file_path="old.py", old_text="b = 2", new_text="b = 20")
    run(h, write_file, file_path="new/file.py", content="x = 1\n")
    h.end_request()
    assert h.undo() == {"restored": ["old.py"], "deleted": ["new/file.py"], "kept": []}
    assert (sandbox / "old.py").read_bytes() == original       # both edits gone, line endings intact
    assert not (sandbox / "new" / "file.py").exists()
    assert h.undo() is None


def test_undo_goes_back_one_request_at_a_time(sandbox):
    h = UndoHistory()
    for text in ("one", "two", "three"):
        run(h, write_file, file_path="f.txt", content=text)
        h.end_request()
    h.undo()
    assert (sandbox / "f.txt").read_text() == "two"
    h.undo()
    assert (sandbox / "f.txt").read_text() == "one"


def test_undo_never_overwrites_later_changes(sandbox):
    (sandbox / "f.txt").write_text("before")
    h = UndoHistory()
    run(h, write_file, file_path="f.txt", content="by ouro")
    h.end_request()
    (sandbox / "f.txt").write_text("my own work")
    assert h.undo() == {"restored": [], "deleted": [], "kept": ["f.txt"]}
    assert (sandbox / "f.txt").read_text() == "my own work"


def test_requests_without_changes_are_skipped(sandbox):
    h = UndoHistory()
    run(h, write_file, file_path="f.txt", content="x")
    h.end_request()
    h.before_change("edit_file", {"file_path": "f.txt"})       # approved, but the edit failed
    h.before_change("write_file", {"file_path": "../outside.txt"})
    h.before_change("bash_tool", {"command": "ls"})
    h.end_request()
    assert h.undo()["deleted"] == ["f.txt"]


# ── Always allow ───────────────────────────────────────────────────

def test_always_for_a_command_covers_only_that_command():
    a = Approvals()
    a.remember("bash_tool", {"command": "pytest -q"})
    assert a.allows("bash_tool", {"command": " pytest -q "})
    assert not a.allows("bash_tool", {"command": "pytest -q; rm -rf ."})
    assert not a.allows("bash_tool", {"command": "pytest -q", "workdir": "other"})
    assert not a.allows("write_file", {"file_path": "a.py"})


def test_always_for_files_does_not_cover_commands():
    a = Approvals()
    a.remember("edit_file", {"file_path": "a.py"})
    assert a.allows("write_file", {"file_path": "b.py"})
    assert not a.allows("bash_tool", {"command": "ls"})
    a.clear()
    assert not a.allows("write_file", {"file_path": "b.py"})


@pytest.mark.parametrize("tool, answer, approved, remembered", [
    ("bash_tool", "y", True, False), ("bash_tool", "", False, False), ("bash_tool", "n", False, False),
    ("bash_tool", "a", True, True), ("edit_file", "always", True, True),
    ("code_exec", "a", False, False), ("code_exec", "yes", True, False),
])
def test_answers(monkeypatch, tool, answer, approved, remembered):
    monkeypatch.setattr(cli, "approvals", Approvals())
    monkeypatch.setattr(cli.console, "input", lambda prompt: answer)
    args = {"command": "ls", "file_path": "a.py"}
    assert cli.approve_tool_call(tool, args) is approved
    assert cli.approvals.allows(tool, args) is remembered
