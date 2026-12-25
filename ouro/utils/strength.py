"""
How strong is the test behind a proof? Ouro makes small mistakes in the new
code on purpose, one at a time, and looks whether the test notices.

    if total >= limit:   →   if total > limit:      does a test fail now?

Everything happens in a temporary copy of the project; the real files are never
touched. Before it counts anything, the copy has to behave like the project:
the test passes there, and fails with the old code. Otherwise, for example
because the test needs files that aren't in the copy, there is no result.

Only Python code is changed this way. A change that goes unnoticed isn't always
a gap: some make no difference to what the code does.
"""
import ast
import difflib
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional

from ouro.utils import repo_map, secure_fs
from ouro.utils.stop import run

MAX_MISTAKES = 8
MAX_SECONDS = 30            # for all of them together
FIRST_RUN_SECONDS = 60
MAX_COPY_BYTES = 50_000_000


class Mistake(NamedTuple):
    file: str
    line: int
    label: str
    source: bytes


def on() -> bool:
    return os.getenv("OURO_STRENGTH", "").strip().lower() != "off"


# ── A copy to break things in ──────────────────────────────────────

class Copy:
    """A temporary copy of the project's files (not ignored or hidden ones) to run a test in."""

    def __init__(self, command: str):
        self._folder = tempfile.TemporaryDirectory(prefix="ouro-proof-", ignore_cleanup_errors=True)
        self.root = Path(self._folder.name).resolve()
        self.command = self._with_full_path(command)

    def __enter__(self) -> "Copy":
        return self

    def __exit__(self, *_) -> None:
        self._folder.cleanup()

    @staticmethod
    def _with_full_path(command: str) -> str:
        """The project's own Python, such as .venv/bin/python, isn't in the copy."""
        found = re.match(r'"([^"]+)"|(\S+)', command)
        name = (found.group(1) or found.group(2)) if found else ""
        program = secure_fs.PROJECT_ROOT / name
        if not re.search(r"[\\/]", name) or os.path.isabs(name) or not (program.exists() or Path(f"{program}.exe").exists()):
            return command
        return f'"{program}"' + command[found.end():]

    def fill(self, also: List[str]) -> bool:
        """Copy the files, and `also` even if git ignores them. Returns False if the project is too big."""
        names = repo_map.files()
        if len(names) >= repo_map.MAX_FILES:
            return False
        size = 0
        for name in dict.fromkeys(names + also):
            source = Path(secure_fs.resolve_path(name))
            if not source.is_file():
                continue
            size += source.stat().st_size
            if size > MAX_COPY_BYTES:
                return False
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        return True

    def put(self, name: str, content: Optional[bytes]) -> None:
        """Give a file other content; None removes it."""
        target = self.root / name
        if content is None:
            target.unlink(missing_ok=True)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    def run(self, timeout: float) -> subprocess.CompletedProcess:
        # No .pyc files: Python could take an old one for a file changed within the same second.
        paths = [str(self.root), str(self.root / "src"), os.environ.get("PYTHONPATH", "")]
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": os.pathsep.join(p for p in paths if p)}
        return run(self.command, timeout=timeout, shell=True, cwd=str(self.root), env=env,
                   executable="/bin/bash" if os.name != "nt" else None)


def with_old_code(command: str, old: Dict[str, Optional[bytes]], tests: List[str]) -> Optional[tuple]:
    """
    (exit code, output) of the test as it is now, run with the code as it was.
    None if that can't be tried here: the test doesn't even pass in a copy.
    """
    try:
        with Copy(command) as copy:
            if not copy.fill([*old, *tests]) or copy.run(FIRST_RUN_SECONDS).returncode != 0:
                return None
            for name, content in old.items():
                copy.put(name, content)
            result = copy.run(FIRST_RUN_SECONDS)
            return result.returncode, (result.stdout + "\n" + result.stderr).strip()
    except (OSError, secure_fs.SecurityError, subprocess.SubprocessError):
        return None


# ── Mistakes ───────────────────────────────────────────────────────

_COMPARE = {ast.Lt: ("<", "<="), ast.LtE: ("<=", "<"), ast.Gt: (">", ">="), ast.GtE: (">=", ">"),
            ast.Eq: ("==", "!="), ast.NotEq: ("!=", "=="), ast.In: ("in", "not in"), ast.NotIn: ("not in", "in"),
            ast.Is: ("is", "is not"), ast.IsNot: ("is not", "is")}
_MATH = {ast.Add: ("+", "-"), ast.Sub: ("-", "+"), ast.Mult: ("*", "/"), ast.Div: ("/", "*"),
         ast.FloorDiv: ("//", "*"), ast.Mod: ("%", "*")}


def _changed_lines(old: Optional[bytes], new: bytes) -> set:
    """Line numbers in `new` that are new or different."""
    before, after = (old or b"").splitlines(), new.splitlines()
    lines = set()
    for tag, _, _, start, end in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if tag in ("replace", "insert"):
            lines.update(range(start + 1, end + 1))
    return lines


def mistakes(name: str, old: Optional[bytes], new: bytes) -> List[Mistake]:
    """Small wrong versions of the changed lines, the most telling ones of each line first."""
    try:
        new.decode("utf-8")
        tree = ast.parse(new)
    except (ValueError, SyntaxError, RecursionError):
        return []
    changed = _changed_lines(old, new)
    starts = [0]
    for line in new.split(b"\n"):
        starts.append(starts[-1] + len(line) + 1)
    found: List[tuple] = []         # (rank, line, mistake)
    seen = {ast.dump(tree)}
    skip = set()                    # annotations and docstrings: changing them does nothing
    for node in ast.walk(tree):
        for part in (getattr(node, "annotation", None), getattr(node, "returns", None)):
            if isinstance(part, ast.AST):
                skip.update(map(id, ast.walk(part)))

    def at(line, column):
        return starts[line - 1] + column

    def add(rank, line, start, end, text, label):
        if line not in changed:
            return
        source = new[:start] + text.encode() + new[end:]
        try:
            shape = ast.dump(ast.parse(source))
        except (SyntaxError, ValueError):
            return
        if shape not in seen:
            seen.add(shape)
            found.append((rank, line, Mistake(name, line, label, source)))

    def swap(rank, left, right, words):
        """Replace the operator between two expressions."""
        start, end = at(left.end_lineno, left.end_col_offset), at(right.lineno, right.col_offset)
        operator = re.search(re.escape(words[0]).replace(r"\ ", r"\s+").encode(), new[start:end])
        if operator:
            line = left.end_lineno + new[start:start + operator.start()].count(b"\n")
            add(rank, line, start + operator.start(), start + operator.end(), words[1], f"`{words[1]}` instead of `{words[0]}`")

    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            swap(0, node.left, node.comparators[0], _COMPARE[type(node.ops[0])])
        elif isinstance(node, ast.BoolOp):
            words = ("and", "or") if isinstance(node.op, ast.And) else ("or", "and")
            swap(1, node.values[0], node.values[1], words)
        elif isinstance(node, ast.BinOp) and type(node.op) in _MATH:
            swap(1, node.left, node.right, _MATH[type(node.op)])
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            add(1, node.lineno, at(node.lineno, node.col_offset), at(node.operand.lineno, node.operand.col_offset),
                "", "without the `not`")
        elif isinstance(node, ast.Constant) and type(node.value) in (int, float, bool):
            other = str(not node.value) if isinstance(node.value, bool) else repr(node.value + 1)
            add(2, node.lineno, at(node.lineno, node.col_offset), at(node.end_lineno, node.end_col_offset),
                other, f"`{other}` instead of `{node.value}`")
        elif isinstance(node, ast.Return) and node.value is not None:
            add(3, node.lineno, at(node.value.lineno, node.value.col_offset),
                at(node.value.end_lineno, node.value.end_col_offset), "None", "return nothing")
        elif isinstance(node, (ast.Raise, ast.AugAssign)) or (
                isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)):
            add(3, node.lineno, at(node.lineno, node.col_offset), at(node.end_lineno, node.end_col_offset),
                "pass", "leave this line out")
    # One for each line first, then a second one, and so on.
    turns: Dict[int, int] = {}
    ordered = []
    for rank, line, mistake in sorted(found, key=lambda f: (f[0], f[1])):
        turns[line] = turns.get(line, 0) + 1
        ordered.append((turns[line], rank, line, mistake))
    return [mistake for *_, mistake in sorted(ordered, key=lambda o: o[:3])]


# ── The check ──────────────────────────────────────────────────────

def measure(command: str, old: Dict[str, Optional[bytes]], tests: List[str]) -> dict:
    """
    Try mistakes in the changed files (`old` has their content from before).

    Returns {"tried": n, "noticed": n, "missed": [text], "note": why there is no result, or ""}.
    """
    result = {"tried": 0, "noticed": 0, "missed": [], "note": ""}

    def without(note: str) -> dict:
        result["note"] = note
        return result

    if not on():
        return without("turned off")
    lists = []
    for name, content in old.items():
        if name.endswith(".py"):
            try:
                lists.append(mistakes(name, content, Path(secure_fs.resolve_path(name)).read_bytes()))
            except (OSError, secure_fs.SecurityError):
                continue
    # Take turns between the files.
    plan = [m for turn in range(MAX_MISTAKES) for found in lists for m in found[turn:turn + 1]][:MAX_MISTAKES]
    if not plan:
        return without("there was no changed Python code to try it on")
    try:
        with Copy(command) as copy:
            if not copy.fill([*old, *tests]):
                return without("the project is too big to copy")
            started = time.monotonic()
            if copy.run(FIRST_RUN_SECONDS).returncode != 0:
                return without("the test doesn't run in a copy of the project")
            took = time.monotonic() - started
            now = {name: (copy.root / name).read_bytes() if (copy.root / name).is_file() else None for name in old}
            for name, content in old.items():
                copy.put(name, content)
            if copy.run(FIRST_RUN_SECONDS).returncode == 0:
                return without("in a copy of the project, the test doesn't use the copied code")
            for name, content in now.items():
                copy.put(name, content)
            end = time.monotonic() + MAX_SECONDS
            for mistake in plan:
                if time.monotonic() + took > end:
                    break
                copy.put(mistake.file, mistake.source)
                try:
                    noticed = copy.run(max(5.0, took * 4)).returncode != 0
                except subprocess.TimeoutExpired:       # an endless loop: the test would never pass
                    noticed = True
                copy.put(mistake.file, now[mistake.file])
                result["tried"] += 1
                result["noticed"] += noticed
                if not noticed:
                    result["missed"].append(f"{mistake.file} line {mistake.line}: {mistake.label}")
    except subprocess.TimeoutExpired:
        return without("the test takes too long to repeat")
    except (OSError, secure_fs.SecurityError, subprocess.SubprocessError) as e:
        return without(f"the project could not be copied ({e})")
    return result if result["tried"] else without("the test takes too long to repeat")
