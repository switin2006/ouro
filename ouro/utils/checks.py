"""
Checks that run by themselves right after Ouro changes a file.

Built in, for the file that was changed. These only read the code, never run it:
    Python       syntax, and names that don't exist (pyflakes)
    JSON, TOML   syntax
    JavaScript   syntax, if node is installed
    Go, PHP      syntax, if gofmt or php is installed

A project can add its own under "checks" in .ouro/settings.json, such as
{"*.ts": "npx tsc --noEmit", "*.py": "ruff check {file}"}. Those are commands,
so they only run once the user trusts the file (see permissions.py).

The model gets the problems together with the result of its edit. Problems
the file already had when the request began are left out.
"""
import fnmatch
import json
import os
import re
import subprocess
import tempfile
import threading
import warnings
from typing import Dict, List, Optional

from ouro.utils import secure_fs
from ouro.utils.stop import run

MAX_PROBLEMS = 8
MAX_COMMAND_OUTPUT = 2_000
SYNTAX_TIMEOUT = 10
COMMAND_TIMEOUT = 60
SAFE_NAME = re.compile(r"[\w./ +@=,-]+")        # nothing a shell could take for a command
OPEN_NOTE = (
    "[Ouro] Files you changed in this request still have problems:\n{problems}\n"
    "Fix what you caused before you give your final answer. If something isn't a real problem or was there before, "
    "leave it and say so in your summary."
)

_lock = threading.Lock()
_before: Dict[str, Optional[bytes]] = {}        # path → content when the request began
_old: Dict[str, set] = {}                       # path → problems it had then
_open: Dict[str, str] = {}                      # path → name, of files that failed their last check


def reset() -> None:
    """A new request begins."""
    with _lock:
        _before.clear()
        _old.clear()
        _open.clear()


# ── Built-in checks ────────────────────────────────────────────────

def _python(path: str, source: bytes) -> List[str]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            compile(source, path, "exec", dont_inherit=True)        # only compiles, runs nothing
        except SyntaxError as e:
            return [f"line {e.lineno}: {e.msg}"]
        except (ValueError, RecursionError, MemoryError):
            return []
        try:
            import ast
            from pyflakes import checker, messages
        except ImportError:
            return []
        serious = tuple(getattr(messages, name) for name in (
            "UndefinedName", "UndefinedLocal", "UndefinedExport", "DuplicateArgument", "ReturnOutsideFunction",
            "YieldOutsideFunction", "ContinueOutsideLoop", "BreakOutsideLoop", "AssertTuple", "IfTuple",
            "PercentFormatMissingArgument", "PercentFormatPositionalCountMismatch", "StringDotFormatMissingArgument",
        ) if hasattr(messages, name))
        try:
            found = checker.Checker(ast.parse(source), path).messages
        except Exception:       # a checker's own bug must not get in the way of an edit
            return []
    return [f"line {m.lineno}: {m.message % m.message_args}"
            for m in sorted(found, key=lambda m: m.lineno) if isinstance(m, serious)]


def _json(path: str, source: bytes) -> List[str]:
    try:
        text = source.decode("utf-8-sig")
        json.loads(text)
    except json.JSONDecodeError as e:
        if re.search(r"^\s*(//|/\*)", text, re.MULTILINE):      # JSON with comments, such as tsconfig.json
            return []
        return [f"line {e.lineno}: {e.msg}"]
    except ValueError:
        return []
    return []


def _toml(path: str, source: bytes) -> List[str]:
    try:
        import tomllib
    except ImportError:         # Python 3.10
        return []
    try:
        tomllib.loads(source.decode("utf-8"))
    except tomllib.TOMLDecodeError as e:
        return [str(e)]
    except ValueError:
        return []
    return []


def _program(name: str, *args):
    """A check by another program that only parses the file."""
    def check(path: str, source: bytes) -> List[str]:
        program = secure_fs.find_program(name)
        if not program:
            return []
        try:
            done = run([program, *args, path], timeout=SYNTAX_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            return []
        if done.returncode == 0:
            return []
        return _READERS[name](path, done.stderr + "\n" + done.stdout)
    return check


def _read_node(path: str, output: str) -> List[str]:
    message = re.search(r"^SyntaxError: (.*)$", output, re.MULTILINE)
    line = re.search(r"^.*:(\d+)\r?$", output, re.MULTILINE)
    # Modules, JSX and Flow are fine in many projects; node alone can't tell.
    if not message or re.search(r"import statement|import\.meta|'export'|token '<'|token ':'", message[1]):
        return []
    return [f"line {line[1]}: {message[1]}" if line else message[1]]


def _read_gofmt(path: str, output: str) -> List[str]:
    return [f"line {n}: {text.strip()}" for n, text in re.findall(r":(\d+):\d+: (.*)", output)]


def _read_php(path: str, output: str) -> List[str]:
    found = re.search(r"(?:Parse|Fatal) error:\s*(.*?) in .* on line (\d+)", output)
    return [f"line {found[2]}: {found[1]}"] if found else []


_READERS = {"node": _read_node, "gofmt": _read_gofmt, "php": _read_php}
BUILT_IN = {
    ".py": _python, ".pyi": _python, ".json": _json, ".toml": _toml,
    **dict.fromkeys((".js", ".mjs", ".cjs"), _program("node", "--check")),
    ".go": _program("gofmt", "-e", "-l"),
    ".php": _program("php", "-l"),
}


def _built_in(path: str, source: Optional[bytes] = None) -> List[str]:
    """Problems in a file, or in other content for it."""
    check = BUILT_IN.get(os.path.splitext(path)[1].lower())
    if check is None:
        return []
    if source is None:
        try:
            with open(path, "rb") as f:
                return check(path, f.read())
        except OSError:
            return []
    if check in (_python, _json, _toml):
        return check(path, source)
    with tempfile.TemporaryDirectory(prefix="ouro-check-") as folder:       # other programs need a file
        copy = os.path.join(folder, "before" + os.path.splitext(path)[1])
        with open(copy, "wb") as f:
            f.write(source)
        return check(copy, source)


def _without_line(problem: str) -> str:
    return re.sub(r"\bline \d+(, column \d+)?:?", "", problem)


# ── The project's own checks ───────────────────────────────────────

def _commands(path: str) -> List[str]:
    """The project's check commands for this file, ready to run."""
    from ouro import permissions

    name = os.path.relpath(path, secure_fs.PROJECT_ROOT).replace("\\", "/")
    found = []
    for pattern, command in permissions.settings().checks.items():
        if not fnmatch.fnmatch(name, pattern):
            continue
        if "{file}" in command:
            if not SAFE_NAME.fullmatch(name) or name.startswith("-"):
                continue
            command = command.replace("{file}", f'"{name}"')
        if permissions.decide("bash_tool", {"command": command}).action != "deny":
            found.append(command)
    return found


def _run_command(command: str) -> str:
    """What a check command complains about, or ""."""
    try:
        done = run(command, timeout=COMMAND_TIMEOUT, shell=True, cwd=str(secure_fs.PROJECT_ROOT),
                   executable="/bin/bash" if os.name != "nt" else None)
    except subprocess.TimeoutExpired:
        return f"`{command}` took longer than {COMMAND_TIMEOUT} seconds and was stopped"
    except (OSError, subprocess.SubprocessError) as e:
        return f"`{command}` could not run: {e}"
    if done.returncode == 0:
        return ""
    output = "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())
    if len(output) > MAX_COMMAND_OUTPUT:
        output = output[:MAX_COMMAND_OUTPUT] + "\n... [cut]"
    return f"`{command}` failed (this can include older problems):\n{output}"


# ── Around an edit ─────────────────────────────────────────────────

def _on() -> bool:
    from ouro import permissions

    return permissions.settings().check_files and os.getenv("OURO_CHECKS", "").strip().lower() != "off"


def before_edit(path: str) -> None:
    """Call before a file tool changes a file: keeps what it was like when the request began."""
    with _lock:
        if path in _before:
            return
    try:
        with open(path, "rb") as f:
            content = f.read()
    except OSError:
        content = None
    with _lock:
        _before.setdefault(path, content)


def problems(path: str) -> List[str]:
    """What is wrong with a file now that wasn't when the request began."""
    found = _built_in(path)
    if found:
        with _lock:
            content, old = _before.get(path), _old.get(path)
        if old is None:
            old = {_without_line(p) for p in _built_in(path, content)} if content is not None else set()
            with _lock:
                _old[path] = old
        found = [p for p in found if _without_line(p) not in old]
    if not found:               # a file that can't be parsed only gives a linter the same error again
        found = [text for text in map(_run_command, _commands(path)) if text]
    if len(found) > MAX_PROBLEMS:
        found = found[:MAX_PROBLEMS] + [f"... and {len(found) - MAX_PROBLEMS} more"]
    return found


def after_edit(path: str, name: str) -> List[str]:
    """Check a file that was just changed. Returns the new problems."""
    if not _on():
        return []
    found = problems(path)
    with _lock:
        if found:
            _open[path] = name
        else:
            _open.pop(path, None)
    return found


def still_open() -> str:
    """The problems left in the files changed in this request, checked again, or ""."""
    with _lock:
        left = dict(_open)
    lines = []
    for path, name in left.items():
        found = after_edit(path, name) if os.path.exists(path) else []
        lines += [f"- {name}: {problem}" for problem in found]
    return "\n".join(lines)


def for_model(name: str, found: List[str]) -> str:
    return (f"\n\n[Ouro] The automatic check found problems in {name} that weren't there before:\n"
            + "\n".join(f"- {p}" for p in found)
            + "\nFix them now, unless your next edits do.")
