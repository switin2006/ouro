import json

import pytest

from ouro import tool_registry
from ouro.tools.edit import edit_file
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


# ── plan ───────────────────────────────────────────────────────────

def test_plans_are_kept_per_project_and_outside_it(tmp_path, monkeypatch):
    from ouro.tools import plan as plan_tool

    monkeypatch.setattr(plan_tool, "_PLANS_DIR", tmp_path / "ouro" / "plans")
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
    monkeypatch.chdir(tmp_path / "one")
    created = json.loads(plan_tool.plan(action="create", title="T", goal="G", steps=["first", "second"]))
    assert created["status"] == "success"
    assert list((tmp_path / "one").iterdir()) == []
    assert "first" in json.loads(plan_tool.plan(action="view"))["output"]
    monkeypatch.chdir(tmp_path / "two")
    assert "No active plan" in json.loads(plan_tool.plan(action="view"))["output"]
