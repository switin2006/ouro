"""
Turn the result of fix.py into a pull request, or a comment that says why not.

This is the second half of the GitHub helper. It can write to the repository,
so it never runs anything from the patch, and treats the patch and the report
as if a stranger had sent them. It needs only Python, git and gh.
"""
import argparse
import json
import os
import re
import subprocess
from pathlib import Path

MAX_PATCH = 300_000     # bytes
MAX_FILES = 40
MAX_TEXT = 6_000        # characters of the model's text
HIDDEN = "\u200b"       # zero-width space: keeps text readable, but stops GitHub from acting on it


GIT = ("git", "-c", "core.hooksPath=/dev/null")      # never run hooks


class Refused(Exception):
    """The patch is not safe to publish."""


def run(*args, cwd=None, data=None, check=True):
    proc = subprocess.run(args, cwd=cwd, input=data, capture_output=True)
    if check and proc.returncode != 0:
        raise RuntimeError(f"{' '.join(args)[:120]} failed: {proc.stderr.decode('utf-8', 'replace').strip()[:500]}")
    return proc


def plain(value, limit=MAX_TEXT):
    """
    Untrusted Markdown that can't notify people, link to or close issues, load
    images or hide anything in HTML.
    """
    text = str(value or "")
    text = "".join(c for c in text if c in "\n\t" or c.isprintable())
    if len(text) > limit:
        text = text[:limit] + " …"
    text = re.sub(r"#(?=\d)", "#" + HIDDEN, text)       # "#12" is an issue, "## Title" is fine
    for mark in ("@", "<", "![", "://", "GH-", "gh-"):
        text = text.replace(mark, mark[0] + HIDDEN + mark[1:])
    return text


def code(value, limit=300):
    """Untrusted text on one line of a code block."""
    return " ".join(str(value or "").replace("`", "'").split())[:limit]


def forbidden(path):
    """Why a file may not be part of a patch, or None."""
    parts = path.lower().split("/")
    if parts[0] == ".github" or parts[-1] == "codeowners":
        return "it controls how the repository is automated or reviewed"
    if any(p.startswith(".git") for p in parts) and parts[-1] != ".gitignore":
        return "it changes how git works"
    if any(p == ".env" or p.startswith(".env.") for p in parts) and not parts[-1].endswith(".example"):
        return "such files hold secrets"
    return None


def stage(repo, patch):
    """Apply the patch to the index of a clean checkout and check the result. Returns the changed files."""
    if len(patch) > MAX_PATCH:
        raise Refused(f"the change is too large ({len(patch) // 1000} KB)")
    applied = run(*GIT, "apply", "--index", "--whitespace=nowarn", "-", cwd=repo, data=patch, check=False)
    if applied.returncode != 0:
        raise Refused("the change does not apply to the repository")
    # Judge what git made of the patch, not what the patch says about itself.
    raw = run(*GIT, "diff", "--cached", "--raw", "--no-renames", "-z", "HEAD", cwd=repo).stdout.decode("utf-8", "replace")
    fields = raw.split("\0")[:-1]
    files = []
    for info, path in zip(fields[::2], fields[1::2]):
        old_mode, new_mode = info.lstrip(":").split()[:2]
        if not {old_mode, new_mode} <= {"000000", "100644", "100755"}:
            raise Refused(f"`{code(path)}` is a link or a submodule")
        reason = forbidden(path)
        if reason:
            raise Refused(f"it touches `{code(path)}`, and {reason}")
        files.append(path)
    if not files:
        raise Refused("it changes nothing")
    if len(files) > MAX_FILES:
        raise Refused(f"it changes {len(files)} files")
    numbers = run(*GIT, "diff", "--cached", "--numstat", "--no-renames", "HEAD", cwd=repo).stdout.decode("utf-8", "replace")
    if any(line.startswith("-\t-\t") for line in numbers.splitlines()):
        raise Refused("it contains a binary file, which can't be reviewed")
    return files


def proof_section(proof):
    proof = proof if isinstance(proof, dict) else {}
    if proof.get("proven") is not True:
        return f"### ⚠️ Not proven\n\n{plain(proof.get('reason') or 'There is no proof.', 500)} Please check this change with extra care."
    return (
        "### 🧪 Proven\n\n"
        f"```\n✗ before the fix  {code(proof.get('before'))}\n✓ after the fix   {code(proof.get('after'))}\n\n"
        f"Test  {code(proof.get('command'))}\n```\n\n"
        "The same test ran twice in a fresh container: with the original code, and with this change. "
        "It doesn't show that nothing else broke."
    )


def pull_request(number, title, report, user, run_url):
    """(title, body) of the pull request."""
    name = " ".join(plain(title, 80).split())
    body = (
        f"Fixes #{number}\n\n{plain(report.get('answer'))}\n\n{proof_section(report.get('proof'))}\n\n---\n"
        f"Written by [Ouro](https://github.com/switin2006/ouro) with {plain(report.get('model'), 100)}, "
        f"started by {user}. Review it like any other change before you merge it. [Log]({run_url})"
    )
    return f"Fix #{number}: {name}", body


def load(folder):
    """(report, patch) from fix.py, or a failed report if it left none."""
    try:
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        patch = (folder / "patch.diff").read_bytes()
    except (OSError, ValueError):
        report, patch = None, b""
    if not isinstance(report, dict):
        report = {"outcome": "failed", "reason": "The run ended without a result."}
    return report, patch


def publish(event, report, patch, repo, repository, run_id, run_url, gh):
    """Open the pull request or comment on the issue. `gh(*args, body)` runs the GitHub CLI."""
    number, user = int(event["issue"]["number"]), event["sender"]

    def comment(text):
        gh("issue", "comment", str(number), "--repo", repository, "--body-file", "-", body=text + f"\n\n[Log]({run_url})")

    if report.get("outcome") == "no_change":
        return comment("Ouro looked into this and changed nothing:\n\n" + plain(report.get("answer")))
    if report.get("outcome") != "fixed":
        return comment("Ouro could not solve this.\n\n" + plain(report.get("reason"), 2000))
    try:
        stage(repo, patch)
    except Refused as e:
        return comment(f"Ouro wrote a change, but it was not published: {e}.")

    title, body = pull_request(number, event["issue"]["title"], report, user["login"], run_url)
    branch = f"ouro/issue-{number}-{run_id}"
    author = ("-c", f"user.name={user['login']}", "-c", f"user.email={user['id']}+{user['login']}@users.noreply.github.com")
    run(*GIT, "switch", "-q", "-c", branch, cwd=repo)
    run(*GIT, *author, "commit", "-q", "--no-verify", "-F", "-",
        cwd=repo, data=title.encode("utf-8"))
    run(*GIT, "push", "-q", "origin", branch, cwd=repo)
    base = event["repository"]["default_branch"]
    try:
        gh("pr", "create", "--repo", repository, "--base", base, "--head", branch, "--title", title, "--body-file", "-", body=body)
    except RuntimeError as e:
        print(e)
        link = f"https://github.com/{repository}/compare/{base}...{branch}?expand=1"
        comment(f"Ouro has a fix, but could not open the pull request. [Open it yourself]({link}).\n\n"
                "To let Ouro do it: Settings → Actions → General → *Allow GitHub Actions to create and approve pull requests*.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", required=True, help="a clean checkout of the repository")
    parser.add_argument("--result", required=True, help="the folder fix.py wrote")
    parser.add_argument("--event", default=os.getenv("GITHUB_EVENT_PATH"))
    args = parser.parse_args()
    event = json.loads(Path(args.event).read_text(encoding="utf-8"))
    repository, run_id = os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"]
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    report, patch = load(Path(args.result))
    publish(event, report, patch, args.repo, repository, f"{run_id}-{attempt}",
            f"https://github.com/{repository}/actions/runs/{run_id}",
            gh=lambda *a, body: run("gh", *a, data=body.encode("utf-8")))


if __name__ == "__main__":
    main()
