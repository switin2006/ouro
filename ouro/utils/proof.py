"""
Proof that a bug was fixed or a feature works: the same test fails before the
change and passes after it.

Ouro runs the test itself both times, so the result doesn't rest on what the
model says. A proof counts only if
  - the test really failed before (not: the command was wrong, or found no tests),
  - the same command passes afterwards, and
  - the test files are unchanged since they failed. If they did change, for
    example because the test was made stronger, Ouro runs the new test with the
    old code in a temporary copy, where it has to fail as well.

Afterwards strength.py looks how well the test guards the new code, and
report() turns it all into a page to share.
"""
import difflib
import hashlib
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Dict, List, Optional

from ouro import __version__
from ouro.utils import secure_fs, strength
from ouro.utils.config import Config
from ouro.utils.secure_fs import SecurityError, resolve_path
from ouro.utils.stop import run

# Text and looks: a test of these would mostly repeat the change.
NOT_CODE = (".md", ".txt", ".rst", ".html", ".css", ".scss", ".svg")
NOT_RUN = re.compile(
    r"is not recognized as an internal|command not found|No module named pytest"
    r"|no tests ran|Ran 0 tests|No tests found|can't open file", re.I)
# How a test fails that can't even load because the feature isn't there yet.
MISSING = re.compile(r"^(E\s+)?(ImportError|ModuleNotFoundError|AttributeError|NameError)\b", re.M)
KINDS = ("fix", "feature")

FIRST_NOTE = (
    "Nothing was changed yet. Before the code changes, prove the bug first, or that the feature is missing:\n"
    "1. Write a test that fails now: because of the bug, or because the feature isn't there yet.\n"
    "2. Call prove_fix with stage='before', the command and the test_files, and kind='fix' or kind='feature'. "
    "Running the test with bash_tool doesn't count as a proof.\n"
    "3. Then make the change, and call prove_fix with stage='after'.\n"
    "If this is neither a bug fix nor a feature, such as a cleanup, or its behavior can't be tested here (such as the "
    "look of a page), send the same change again."
)
FINISH_NOTE = (
    "[Ouro] You showed the failing test but not that it passes now. Call prove_fix with stage='after'. "
    "If that isn't possible, give your final answer and say that the change is not proven, and why."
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


def check_failure(command: str, code: int, output: str, kind: str = "fix") -> None:
    """Raise ProofError unless this run shows the bug, or that the feature is missing: the test ran, and failed."""
    if code == 0 and kind == "feature":
        raise ProofError(
            "The test passes already, so it doesn't show that the feature is missing. Test the new behavior itself. "
            "If you already added the feature, take it out first.\n" + output)
    if code == 0:
        raise ProofError(
            "The test passes, so it doesn't show the bug. Change the test so that it fails because of the bug, "
            "then call prove_fix with stage='before' again. "
            "If you already changed the code, put the original back first.\n" + output)
    if kind == "feature" and code in (1, 2) and MISSING.search(output) and not NOT_RUN.search(output):
        return
    if NOT_RUN.search(output) or code in (126, 127, 9009) or ("pytest" in command and code != 1):
        raise ProofError(
            "The test didn't get to run, so this failure doesn't show the bug. Fix the command or the test. "
            "If the test file can't be loaded because of the bug, do the import inside the test.\n" + output)


def check_pass(code: int, output: str) -> None:
    """Raise ProofError unless the test ran and passed."""
    if code != 0:
        raise ProofError("The test still fails, so this isn't done yet.\n" + output)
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
        self.request = ""                   # what the user asked for
        self._start()

    def _start(self) -> None:
        self.kind = "fix"
        self.command = ""
        self.tests: Dict[str, str] = {}     # test file -> hash when it failed
        self.changed: List[str] = []        # files changed since then
        self.old: Dict[str, Optional[bytes]] = {}       # their content when it failed; None: didn't exist
        self.strength: Optional[dict] = None            # see strength.measure()
        self.before = ""                    # why it failed
        self.after = ""                     # the summary once it passed

    @property
    def started(self) -> bool:
        return bool(self.before)

    @property
    def done(self) -> bool:
        return bool(self.after)

    def before_change(self, path: str) -> None:
        """Call before a file tool changes a file: keeps the old code."""
        try:
            full = Path(resolve_path(path))
            name = full.relative_to(secure_fs.PROJECT_ROOT).as_posix()      # one name however it is written
            if not self.started or name in self.old or is_test(name):
                return
            self.old[name] = full.read_bytes() if full.is_file() else None
        except (OSError, SecurityError):
            pass

    def note_change(self, path: str) -> None:
        """Call after a file tool changed a file."""
        if self.started:
            name = path.replace("\\", "/")
            if name not in self.changed:
                self.changed.append(name)
            self.after = ""     # an earlier pass says nothing about the new code
            self.strength = None
            forget_report()

    def _run(self, command: str) -> tuple:
        try:
            result = run(
                command, timeout=Config.BASH_TIMEOUT_MS / 1000, shell=True, cwd=resolve_path("."),
                executable="/bin/bash" if os.name != "nt" else None,
            )
        except subprocess.TimeoutExpired:
            raise ProofError("The test took too long and was stopped. Run a smaller test, or give it a time limit.")
        return result.returncode, (result.stdout + "\n" + result.stderr).strip()

    def show_failure(self, command: str, test_files: List[str], kind: str = "fix") -> str:
        """Run the test before the change. It has to fail. Returns its output."""
        if kind not in KINDS:
            raise ProofError("kind must be 'fix' or 'feature'.")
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
        check_failure(command, code, output, kind)
        self._start()
        self.kind, self.command, self.tests, self.before = kind, command, tests, reason(output)
        return output

    def show_pass(self) -> str:
        """Run the same test after the fix. It has to pass. Returns its output."""
        if not self.started:
            raise ProofError("There is no failing test yet. Call prove_fix with stage='before' first.")
        altered = [f for f, digest in self.tests.items() if _hash(f) != digest]
        if altered:
            self._recheck(altered)
        code, output = self._run(self.command)
        check_pass(code, output)
        self.after = last_line(output)
        self.strength = strength.measure(self.command, self.old, list(self.tests)) if self.old else None
        save_report(self.report())
        return output

    def _recheck(self, altered: List[str]) -> None:
        """The test changed since it failed: the new one has to fail with the old code, too."""
        problem = (f"The test changed since it failed: {', '.join(altered)}. The same test has to fail before the change "
                   "and pass after it. ")
        digests = {f: _hash(f) for f in self.tests}
        ran = strength.with_old_code(self.command, self.old, list(self.tests)) if self.old and all(digests.values()) else None
        if ran is None:
            raise ProofError(problem + "Put the test back, or put the original code back and start again.")
        try:
            check_failure(self.command, *ran, self.kind)
        except ProofError as e:
            raise ProofError(problem + "Ouro ran the new test with the old code, and it doesn't fail there as it should. "
                             "Put the test back, or make it test the change.") from e
        self.tests, self.before = digests, reason(ran[1])

    def report(self) -> str:
        """The proof as a Markdown page: for a pull request, or to show someone."""
        what = "feature" if self.kind == "feature" else "bug fix"
        lines = [REPORT_TITLE, "", f"**{what.capitalize()}**, proven on {time.strftime('%Y-%m-%d %H:%M')}: "
                 "the test failed with the old code and passes with the new code.", ""]
        if self.request:
            asked = self.request if len(self.request) <= 600 else self.request[:600] + " ..."
            lines += ["## The request", "", *("> " + line for line in asked.splitlines()), ""]
        lines += ["## The proof", "",
                  _fenced(_without_folders(f"✗ before  {self.before}\n✓ after   {self.after}\n\nTest      {self.command}")), ""]
        found = self.strength
        if found and found["tried"]:
            lines += ["## How strong is the test?", "",
                      f"Ouro made {found['tried']} small mistakes in the new code on purpose, one at a time, in a copy "
                      f"of the project. The test noticed **{found['noticed']} of {found['tried']}**.", ""]
            if found["missed"]:
                lines += ["Not noticed (some may make no real difference):", "",
                          *(f"- {missed}" for missed in found["missed"]), ""]
        lines += ["## The change", ""]
        diffs = [text for name, content in self.old.items() if (text := _diff(name, content))]
        for text in diffs:
            lines += [_fenced(text, "diff"), ""]
        if not diffs:
            lines += ["No files were changed through Ouro's file tools.", ""]
        for name in self.tests:
            lines += [f"## The test: `{name}`", "", _fenced(_read(name), name.rsplit(".", 1)[-1] if "." in name else ""), ""]
        lines += ["## What this doesn't show", "",
                  "Whether the test covers everything that was asked for, and whether anything else broke. "
                  "Read the test, and run the project's full test suite.", "",
                  f"<sub>Made by [Ouro](https://github.com/switin2006/ouro) {__version__}, which ran the test itself.</sub>", ""]
        return "\n".join(lines)


# ── The report of the last proof ───────────────────────────────────

REPORT_TITLE = "# Proof by Ouro"
MAX_SHOWN = 20_000          # characters of each diff or test in the report
_report = ""


def _without_folders(text: str) -> str:
    """The report is meant for others: leave out where the project is and the user's name in the path."""
    for folder, short in ((str(secure_fs.PROJECT_ROOT), "."), (str(Path.home()), "~")):
        for written in {folder, folder.replace("\\", "/"), folder.replace("\\", "\\\\")}:
            text = re.sub(re.escape(written), lambda _: short, text, flags=re.I if os.name == "nt" else 0)
    return text


def _read(name: str) -> str:
    try:
        return Path(resolve_path(name)).read_text(encoding="utf-8", errors="replace")
    except (OSError, SecurityError):
        return ""


def _diff(name: str, old: Optional[bytes]) -> str:
    before = (old or b"").decode("utf-8", "replace").splitlines()
    return "\n".join(difflib.unified_diff(
        before, _read(name).splitlines(), "/dev/null" if old is None else f"a/{name}", f"b/{name}", lineterm=""))


def _fenced(text: str, language: str = "") -> str:
    """A code block that the text can't end early."""
    if len(text) > MAX_SHOWN:
        text = text[:MAX_SHOWN] + "\n... [cut]"
    longest = max((len(ticks) for ticks in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text.rstrip()}\n{fence}"


def save_report(text: str) -> None:
    global _report
    _report = text


def forget_report() -> None:
    save_report("")


def last_report() -> str:
    """The report of the last finished proof, or ""."""
    return _report


current = Proof()
