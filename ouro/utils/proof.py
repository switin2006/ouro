"""
Proof that a bug was fixed: the same test fails before the fix and passes after it.

Ouro runs the test itself both times, so the result doesn't rest on what the
model says. A proof counts only if
  - the test really failed before (not: the command was wrong, or found no tests),
  - the test files are unchanged since then, and
  - the same command passes afterwards.
"""
import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from ouro.utils.config import Config
from ouro.utils.secure_fs import SecurityError, resolve_path
from ouro.utils.stop import run

# Text and looks: a test of these would mostly repeat the change.
NOT_CODE = (".md", ".txt", ".rst", ".html", ".css", ".scss", ".svg")
NOT_RUN = re.compile(
    r"is not recognized as an internal|command not found|No module named pytest"
    r"|no tests ran|Ran 0 tests|No tests found|can't open file", re.I)

FIRST_NOTE = (
    "Nothing was changed yet. If this fixes a bug, prove the bug first: write a test that fails because of it "
    "(or use an existing one) and call prove_fix with stage='before'. Then make the change. "
    "If it isn't a bug fix, or its behavior can't be tested here (such as the look of a page), send the same change again."
)
FINISH_NOTE = (
    "[Ouro] You showed the failing test but not that it passes now. Call prove_fix with stage='after'. "
    "If that isn't possible, give your final answer and say that the fix is not proven, and why."
)


class ProofError(Exception):
    """A run that proves nothing. The message says why and what to do."""


def is_test(path: str) -> bool:
    """Whether a path looks like a test: in a test folder, or named like one."""
    *folders, name = re.split(r"[\\/]+", path.lower())
    return (
        any(f in ("test", "tests", "spec", "specs", "__tests__") for f in folders)
        or bool(re.search(r"(^|[._-])(tests?|spec)([._-]|$)", name))
        or bool(re.search(r"[a-z0-9]Tests?\.\w+$", re.split(r"[\\/]+", path)[-1]))
    )


def needs_proof(name: str, args: dict) -> bool:
    """Whether a tool call changes existing code that isn't a test."""
    path = str(args.get("file_path") or "")
    if name not in ("edit_file", "write_file") or not path or is_test(path) or path.lower().endswith(NOT_CODE):
        return False
    try:
        return os.path.isfile(resolve_path(path))
    except (SecurityError, OSError):
        return False


def _hash(path: str) -> Optional[str]:
    try:
        return hashlib.sha256(Path(resolve_path(path)).read_bytes()).hexdigest()
    except (OSError, SecurityError):
        return None


def reason(output: str) -> str:
    """The line that says best why a test failed."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    for pattern in (r"^E\s+\S", r"^\w*(Error|Exception)\b", r"\bassert|\bexpected\b|\bFAIL"):
        found = next((line for line in lines if re.search(pattern, line)), None)
        if found:
            return re.sub(r"^E\s+", "", found)
    return lines[-1] if lines else "failed without output"


def check_failure(command: str, code: int, output: str) -> None:
    """Raise ProofError unless this run shows the bug: the test ran, and failed."""
    if code == 0:
        raise ProofError(
            "The test passes, so it doesn't show the bug. Change the test so that it fails because of the bug, "
            "then call prove_fix with stage='before' again. "
            "If you already changed the code, put the original back first.\n" + output)
    if NOT_RUN.search(output) or code in (126, 127, 9009) or ("pytest" in command and code != 1):
        raise ProofError(
            "The test didn't get to run, so this failure doesn't show the bug. Fix the command or the test. "
            "If the test file can't be loaded because of the bug, do the import inside the test.\n" + output)


def check_pass(code: int, output: str) -> None:
    """Raise ProofError unless the test ran and passed."""
    if code != 0:
        raise ProofError("The test still fails, so the bug isn't fixed yet.\n" + output)
    if NOT_RUN.search(output):
        raise ProofError("The command ran no tests, so this proves nothing.\n" + output)


def last_line(output: str) -> str:
    lines = [line.strip(" =") for line in output.splitlines() if line.strip(" =")]
    return lines[-1] if lines else "passed"


class Proof:
    """The proof of the current request, if there is one."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.command = ""
        self.tests: Dict[str, str] = {}     # test file -> hash when it failed
        self.changed: List[str] = []        # files changed since then
        self.before = ""                    # why it failed
        self.after = ""                     # the summary once it passed

    @property
    def started(self) -> bool:
        return bool(self.before)

    @property
    def done(self) -> bool:
        return bool(self.after)

    def note_change(self, path: str) -> None:
        """Call after a file tool changed a file."""
        if self.started:
            name = path.replace("\\", "/")
            if name not in self.changed:
                self.changed.append(name)
            self.after = ""     # an earlier pass says nothing about the new code

    def _run(self, command: str) -> tuple:
        try:
            result = run(
                command, timeout=Config.BASH_TIMEOUT_MS / 1000, shell=True, cwd=resolve_path("."),
                executable="/bin/bash" if os.name != "nt" else None,
            )
        except subprocess.TimeoutExpired:
            raise ProofError("The test took too long and was stopped. Run a smaller test, or give it a time limit.")
        return result.returncode, (result.stdout + "\n" + result.stderr).strip()

    def show_failure(self, command: str, test_files: List[str]) -> str:
        """Run the test before the fix. It has to fail. Returns its output."""
        command = command.strip()
        if not command:
            raise ProofError("Give the command that runs the test.")
        if re.search(r"[|;\n]", command):
            raise ProofError("Give one plain command without pipes or ';', because they hide whether the test failed.")
        if not test_files:
            raise ProofError("Name the test files the command runs.")
        tests = {str(f).replace("\\", "/"): _hash(str(f)) for f in test_files}
        missing = [f for f, digest in tests.items() if digest is None]
        if missing:
            raise ProofError(f"Test file not found in the project: {', '.join(missing)}")

        code, output = self._run(command)
        check_failure(command, code, output)
        self.reset()
        self.command, self.tests, self.before = command, tests, reason(output)
        return output

    def show_pass(self) -> str:
        """Run the same test after the fix. It has to pass. Returns its output."""
        if not self.started:
            raise ProofError("There is no failing test yet. Call prove_fix with stage='before' first.")
        altered = [f for f, digest in self.tests.items() if _hash(f) != digest]
        if altered:
            raise ProofError(
                f"The test changed since it failed: {', '.join(altered)}. The same test has to fail before the fix "
                "and pass after it. Put the test back, or put the original code back and start again.")
        code, output = self._run(self.command)
        check_pass(code, output)
        self.after = last_line(output)
        return output


current = Proof()
