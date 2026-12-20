"""Tests for the half of the GitHub helper that can write: it must distrust the patch and the report."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "helper"))
import publish  # noqa: E402

EVENT = {
    "issue": {"number": 12, "title": "Total is wrong @everyone"}, "sender": {"login": "sam", "id": 7},
    "repository": {"default_branch": "main"},
}
PROOF = {"proven": True, "command": "pytest test_a.py", "before": "assert 1 == 2", "after": "1 passed"}


def git(repo, *args, data=None):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.autocrlf=false", *args],
                          cwd=repo, input=data, capture_output=True, check=True).stdout


@pytest.fixture
def repo(tmp_path):
    """A checkout with a remote to push to."""
    git(tmp_path, "init", "-q", "--bare", "remote.git")
    repo = tmp_path / "repo"
    git(tmp_path, "init", "-q", "-b", "main", "repo")
    git(repo, "config", "core.autocrlf", "false")
    (repo / "a.py").write_bytes(b"x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "start")
    git(repo, "remote", "add", "origin", str(tmp_path / "remote.git"))
    return repo


def new_file(path, content="x\n", mode="100644"):
    lines = content.splitlines()
    return (f"diff --git a/{path} b/{path}\nnew file mode {mode}\n--- /dev/null\n+++ b/{path}\n"
            f"@@ -0,0 +1,{len(lines)} @@\n" + "".join(f"+{line}\n" for line in lines)).encode()


CHANGE = b"diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"


def run_publish(repo, report, patch=b"", fail_pr=False):
    calls = []

    def gh(*args, body):
        calls.append((args, body))
        if fail_pr and args[0] == "pr":
            raise RuntimeError("GitHub Actions is not permitted to create or approve pull requests")

    publish.publish(EVENT, report, patch, repo, "sam/shop", "99-1", "https://log", gh)
    return calls


def branches(repo):
    return git(repo, "ls-remote", "--heads", "origin").decode()


# ── What may be published ──────────────────────────────────────────

def test_a_fix_becomes_a_pull_request(repo):
    [(args, body)] = run_publish(repo, {"outcome": "fixed", "answer": "Fixed it.", "proof": PROOF, "model": "m"}, CHANGE)
    assert args[:2] == ("pr", "create") and "ouro/issue-12-99-1" in args
    assert body.startswith("Fixes #12\n") and "🧪 Proven" in body and "started by sam" in body
    assert "refs/heads/ouro/issue-12-99-1" in branches(repo)
    assert git(repo, "log", "-1", "--format=%an <%ae>").decode().strip() == "sam <7+sam@users.noreply.github.com>"
    assert git(repo, "show", "HEAD:a.py") == b"x = 2\n"


@pytest.mark.parametrize("patch, reason", [
    (new_file(".github/workflows/evil.yml"), "automated or reviewed"),
    (new_file(".GitHub/workflows/evil.yml"), "automated or reviewed"),
    (new_file("docs/CODEOWNERS"), "automated or reviewed"),
    (new_file(".gitattributes"), "how git works"),
    (new_file("sub/.gitmodules"), "how git works"),
    (new_file("app/.env"), "secrets"),
    (new_file("link", "/etc/passwd", mode="120000"), "link or a submodule"),
    (new_file("sub", "Subproject commit " + "a" * 40, mode="160000"), ""),
    (new_file("../outside.py"), "does not apply"),
    (new_file(".git/hooks/pre-commit"), "does not apply"),
    (CHANGE.replace(b"x = 1", b"y = 1"), "does not apply"),
    (b"not a patch", "does not apply"),
    (b"", ""),
    (new_file("big.txt", "x" * publish.MAX_PATCH), "too large"),
    (b"".join(new_file(f"f{i}.py") for i in range(publish.MAX_FILES + 1)), "changes 41 files"),
])
def test_dangerous_patches_are_not_published(repo, patch, reason):
    [(args, body)] = run_publish(repo, {"outcome": "fixed", "proof": PROOF}, patch)
    assert args[:2] == ("issue", "comment") and "not published" in body and reason in body
    assert branches(repo) == ""
    assert not (repo.parent / "outside.py").exists() and not (repo / ".git/hooks/pre-commit").exists()


def test_a_binary_file_is_not_published(repo):
    (repo / "x.bin").write_bytes(bytes(range(256)))
    git(repo, "add", "-A")
    patch = git(repo, "diff", "--cached", "--binary")
    git(repo, "reset", "-q", "--hard")
    [(_, body)] = run_publish(repo, {"outcome": "fixed"}, patch)
    assert "binary" in body


def test_hooks_in_the_checkout_do_not_run(repo):
    for hook in ("pre-commit", "commit-msg", "pre-push", "post-checkout"):
        (repo / ".git/hooks" / hook).write_text("#!/bin/sh\ntouch ../hook-ran\nexit 1\n")
        os.chmod(repo / ".git/hooks" / hook, 0o755)
    [(args, _)] = run_publish(repo, {"outcome": "fixed", "proof": PROOF}, CHANGE)
    assert args[0] == "pr" and not (repo.parent / "hook-ran").exists()


# ── What the model writes ──────────────────────────────────────────

def test_text_cannot_notify_link_or_hide():
    text = publish.plain("@sam fixes #1, org/x#2, GH-3, https://github.com/a/b/issues/4 <!-- x --> ![i](u)\x1b[31m\u202e")
    for mark in ("@sam", "#1", "#2", "GH-3", "://", "<!--", "![", "\x1b", "\u202e"):
        assert mark not in text
    assert len(publish.plain("x" * 99_999)) < publish.MAX_TEXT + 5


def test_the_title_is_one_harmless_line(repo):
    title, _ = publish.pull_request(1, "a\nfixes #5 @all", {}, {"login": "sam"}, "")
    assert "\n" not in title and "#5" not in title and "@all" not in title


def test_proof_text_cannot_leave_its_code_block():
    section = publish.proof_section({**PROOF, "before": "x\n```\n@sam", "command": "a`b"})
    assert section.count("```") == 2 and section.count("`") == 6


@pytest.mark.parametrize("proof", [None, "yes", {}, {"proven": "true"}, {"proven": False, "reason": "no test"}])
def test_without_a_real_proof_it_says_so(proof):
    assert "Not proven" in publish.proof_section(proof)


def test_headings_and_lists_still_work():
    text = "## Summary\n\n1. **Fix:** `a.py` → done\n- [x] tested"
    assert publish.plain(text) == text


# ── When there is nothing to publish ───────────────────────────────

@pytest.mark.parametrize("report, expected", [
    ({"outcome": "no_change", "answer": "It works as documented."}, "It works as documented."),
    ({"outcome": "failed", "reason": "There is no API key."}, "There is no API key."),
    ({"outcome": "surprise"}, "could not solve"),
])
def test_it_explains_on_the_issue(repo, report, expected):
    [(args, body)] = run_publish(repo, report)
    assert args[:2] == ("issue", "comment") and expected in body and "https://log" in body


def test_missing_or_damaged_results(tmp_path):
    assert publish.load(tmp_path)[0]["outcome"] == "failed"
    (tmp_path / "patch.diff").write_bytes(b"")
    (tmp_path / "report.json").write_text(json.dumps(["x"]))
    assert publish.load(tmp_path)[0]["outcome"] == "failed"


def test_when_actions_may_not_open_pull_requests(repo):
    calls = run_publish(repo, {"outcome": "fixed", "proof": PROOF}, CHANGE, fail_pr=True)
    assert calls[-1][0][:2] == ("issue", "comment")
    assert "compare/main...ouro/issue-12-99-1" in calls[-1][1] and "Allow GitHub Actions" in calls[-1][1]
