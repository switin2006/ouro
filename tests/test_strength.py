"""How strong a proof's test is, feature proofs, the report, and /review."""
import json
import os
import shutil
import subprocess
import sys

import pytest

from ouro import cli, review
from ouro.session import UndoHistory
from ouro.tools.prove_fix import prove_fix
from ouro.utils import file_state, proof, strength

COMMAND = f'"{sys.executable}" check_test.py'
OLD = "def fee(total):\n    return 5\n"
NEW = "def fee(total):\n    if total >= 100:\n        return 0\n    return 5\n"
WEAK = "from shop import fee\nassert fee(500) == 0, 'big orders are free'\nprint('1 passed')\n"
STRONG = WEAK.replace("print", "assert fee(100) == 0 and fee(99) == 5, 'limit'\nprint")


@pytest.fixture(autouse=True)
def project(sandbox, monkeypatch):
    monkeypatch.delenv("OURO_STRENGTH", raising=False)
    proof.current.reset()
    proof.forget_report()
    (sandbox / "shop.py").write_text(OLD, encoding="utf-8")
    (sandbox / "check_test.py").write_text(WEAK, encoding="utf-8")
    return sandbox


def before(kind="fix", command=COMMAND):
    return json.loads(prove_fix("before", command, ["check_test.py"], kind))


def change(root, content, name="shop.py"):
    proof.current.before_change(name)
    (root / name).write_text(content, encoding="utf-8")
    proof.current.note_change(name)


def after():
    return json.loads(prove_fix("after"))


# ── Strength ───────────────────────────────────────────────────────

def test_a_weak_test_misses_mistakes_and_a_strong_one_doesnt(project):
    before()
    change(project, NEW)
    result = after()
    assert result["status"] == "success"
    assert "shop.py line 2: `>` instead of `>=`" in result["strength"]["missed"]
    assert "add a case for it to the test" in result["output"]
    # The model makes the test stronger. Ouro checks by itself that it fails with the old code.
    (project / "check_test.py").write_text(STRONG, encoding="utf-8")
    stronger = after()
    assert stronger["status"] == "success", stronger
    assert stronger["strength"]["missed"] == [] and stronger["strength"]["noticed"] >= 3
    assert (project / "shop.py").read_text(encoding="utf-8") == NEW


def test_a_test_changed_to_always_pass_is_refused(project):
    before()
    change(project, NEW)
    (project / "check_test.py").write_text("print('1 passed')\n", encoding="utf-8")
    result = after()
    assert result["status"] == "failed" and "doesn't fail there" in result["error"]
    assert not proof.current.done


def test_only_changed_lines_get_mistakes():
    found = strength.mistakes("a.py", b"def f(x):\n    return x + 1\n",
                              b"def f(x):\n    return x + 1\n\ndef g(x: int = 2) -> bool:\n    return not x and x < 3\n")
    assert found and {m.line for m in found} <= {4, 5}
    assert len({m.source for m in found}) == len(found)


@pytest.mark.parametrize("line, label", [
    ("return a < b", "`<=` instead of `<`"), ("return a == b", "`!=` instead of `==`"),
    ("return a not in b", "`in` instead of `not in`"), ("return a and b", "`or` instead of `and`"),
    ("return a // b", "`*` instead of `//`"), ("return not a", "without the `not`"),
    ("return True", "`False` instead of `True`"), ("return 7", "`8` instead of `7`"),
    ("return (a) + (b)", "`-` instead of `+`"), ("raise ValueError(a)", "leave this line out"),
    ("return 'é' + a", "`-` instead of `+`"),
])
def test_the_kinds_of_mistakes(line, label):
    found = strength.mistakes("a.py", None, f"def f(a, b):\n    {line}\n".encode())
    assert label in [m.label for m in found]
    for mistake in found:
        compile(mistake.source, "a.py", "exec")


def test_windows_line_endings():
    found = strength.mistakes("a.py", None, b"def f(a, b):\r\n    x = 1\r\n    return a < b\r\n")
    assert b"return a <= b\r\n" in [m for m in found if "<=" in m.label][0].source


def test_no_result_when_the_copy_isnt_what_runs(project):
    """The test finds the code by its full path, so changing a copy would say nothing."""
    (project / "check_test.py").write_text(
        f"import runpy\nassert runpy.run_path({str(project / 'shop.py')!r})['fee'](500) == 0, 'x'\nprint('1 passed')\n",
        encoding="utf-8")
    before()
    change(project, NEW)
    result = after()
    assert result["status"] == "success" and result["strength"]["tried"] == 0
    assert "doesn't use the copied code" in result["strength"]["note"]


def test_an_endless_loop_counts_as_noticed(project, monkeypatch):
    monkeypatch.setattr(strength, "MAX_MISTAKES", 1)
    monkeypatch.setattr(strength, "mistakes", lambda *a: [strength.Mistake("shop.py", 1, "loop", b"while True: pass\n")])
    before()
    change(project, NEW)
    assert after()["strength"]["noticed"] == 1


def test_it_can_be_turned_off(project, monkeypatch):
    monkeypatch.setenv("OURO_STRENGTH", "off")
    before()
    change(project, NEW)
    assert after()["strength"]["note"] == "turned off"


# ── Features ───────────────────────────────────────────────────────

FEATURE_TEST = "from shop import discount\n\ndef test_discount():\n    assert discount(200) == 20\n"


def test_a_missing_feature_may_fail_to_import(project):
    (project / "check_test.py").write_text(FEATURE_TEST, encoding="utf-8")
    command = f'"{sys.executable}" -m pytest -q -p no:cacheprovider check_test.py'
    assert before("fix", command)["status"] == "failed"         # a bug needs a test that runs
    red = before("feature", command)
    assert red["status"] == "success" and "discount" in red["before"]
    change(project, OLD + "\n\ndef discount(total):\n    return total // 10\n")
    green = after()
    assert green["kind"] == "feature" and green["strength"]["noticed"] >= 1


def test_a_feature_that_is_there_already_is_no_proof(project):
    change(project, NEW)
    assert "passes already" in before("feature")["error"]
    assert "kind must be" in before("idea")["error"]


# ── The report ─────────────────────────────────────────────────────

def test_the_report_has_everything(project):
    proof.current.request = "make big orders free"
    before()
    change(project, NEW)
    after()
    cli.save_proof()
    text = (project / "ouro-proof.md").read_text(encoding="utf-8")
    for part in ("> make big orders free", "✗ before  AssertionError: big orders are free", "✓ after   1 passed",
                 "+    if total >= 100:", "assert fee(500) == 0", "Not noticed", "What this doesn't show"):
        assert part in text, part


def test_a_change_after_the_proof_takes_the_report_away(project):
    before()
    change(project, NEW)
    after()
    change(project, NEW + "# more\n")
    cli.save_proof()
    assert not (project / "ouro-proof.md").exists()


def test_the_report_never_replaces_another_file(project):
    before()
    change(project, NEW)
    after()
    (project / "notes.md").write_text("mine", encoding="utf-8")
    for name in ("notes.md", "shop.py", "../outside.md"):
        cli.save_proof(name)
    assert (project / "notes.md").read_text(encoding="utf-8") == "mine"
    assert (project / "shop.py").read_text(encoding="utf-8") == NEW
    assert not (project.parent / "outside.md").exists()


def test_the_report_leaves_out_private_folders(project, monkeypatch):
    monkeypatch.setattr(proof.Path, "home", lambda: project.parent)
    text = proof._without_folders(f"{project / 'shop.py'} and {project.as_posix()}/a and {project.parent / 'x'}")
    assert str(project.parent) not in text and project.parent.as_posix() not in text and "~" in text


def test_code_cant_break_out_of_its_block():
    assert proof._fenced("a\n```\nb").startswith("````\n")


# ── /review ────────────────────────────────────────────────────────

def git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=root, check=True,
                   capture_output=True)


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_changes_since_the_last_commit(project):
    (project / "same.py").write_text("x = 1\n", encoding="utf-8")
    (project / "gone.py").write_text("y = 1\n", encoding="utf-8")
    git(project, "init", "-q")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "start")
    (project / "shop.py").write_bytes(NEW.replace("\n", "\r\n").encode())
    (project / "same.py").write_bytes(b"x = 1\r\n")         # only the line endings differ
    (project / "gone.py").unlink()
    (project / "new.py").write_text("z = 1\n", encoding="utf-8")
    (project / ".env").write_text("KEY=hidden-value", encoding="utf-8")
    text, files = review.changes({})
    assert files == ["gone.py", "new.py", "shop.py"]
    assert "+    if total >= 100:" in text and "-    return 5" not in text and "hidden-value" not in text


def test_without_git_the_sessions_changes_count(project, monkeypatch):
    monkeypatch.setattr(review, "_git", lambda *args: None)
    history = UndoHistory()
    history.before_change("edit_file", {"file_path": "shop.py"})
    (project / "shop.py").write_text(NEW, encoding="utf-8")
    history.end_request()
    text, files = review.changes(history.originals())
    assert files == ["shop.py"] and "+    if total >= 100:" in text


def test_the_review_joins_the_conversation(project, monkeypatch):
    from ouro.utils.config import AgentEvent
    from ouro.utils.context import ContextManager

    asked = []

    class Reviewer:
        def __init__(self, kind):
            assert kind == "explore"        # can't change anything

        def chat(self, task):
            asked.append(task)
            yield AgentEvent(type="answer", content="1. **shop.py:2** wrong limit")

    monkeypatch.setattr(cli, "WorkerAgent", Reviewer)
    monkeypatch.setattr(review, "changes", lambda session: ("+ the {focus} diff", ["shop.py"]))
    agent = type("A", (), {"memory": ContextManager({"role": "system", "content": "s"})})()
    cli.review_in_conversation(agent, "the limit")
    assert "look at this in particular: the limit" in asked[0] and "+ the {focus} diff" in asked[0]
    assert [m["role"] for m in agent.memory.messages] == ["system", "user", "assistant"]
    assert "wrong limit" in agent.memory.messages[-1]["content"]


def test_nothing_to_review(project, monkeypatch):
    monkeypatch.setattr(review, "changes", lambda session: ("", []))
    assert cli.run_review() is None
