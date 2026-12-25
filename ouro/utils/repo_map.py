"""
A map of the project: which files there are and what they define.

The prompt gets a short version, so the model starts out knowing where things
are instead of searching for them. The `repo_map` tool shows a folder in
detail. Files that define names used in many other files come first.

Python files are parsed; for other languages a few patterns find the
definitions. Nothing is run and nothing leaves the computer.
"""
import ast
import os
import re
import subprocess
import time
from collections import Counter
from typing import Dict, List, Optional, Tuple

from ouro.utils import secure_fs

MAX_FILES = 2_000
MAX_FILE_BYTES = 200_000
MAX_SECONDS = 3.0           # the prompt's map stops reading files after this
PROMPT_CHARS = 3_500        # about 900 tokens
MIN_FILES = 4               # a smaller project doesn't need a map
SKIP_DIRS = {"node_modules", "venv", "env", "__pycache__", "dist", "build", "target", "vendor", "site-packages"}

_C_LIKE = [r"^\s*(?:export\s+|public\s+|abstract\s+|final\s+|sealed\s+|static\s+|internal\s+)*(?:class|interface|enum|struct|record)\s+(\w+)"]
_JS = [r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w+)",
       r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?(?:class|interface|enum)\s+(\w+)",
       r"^\s*(?:export\s+)?type\s+(\w+)\s*(?:<[^=]*>)?\s*=",
       r"^(?:export\s+)?(?:const|let|var)\s+(\w+)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::[^=]+)?=>"]
PATTERNS = {
    **dict.fromkeys((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte"), _JS),
    ".go": [r"^func\s+(?:\([^)]*\)\s*)?(\w+)", r"^type\s+(\w+)"],
    ".rs": [r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?(?:fn|struct|enum|trait)\s+(\w+)"],
    ".rb": [r"^\s*(?:def\s+(?:self\.)?|class\s+|module\s+)(\w+[?!]?)"],
    ".php": [r"^\s*(?:(?:public|protected|private|static|abstract|final)\s+)*(?:function|class|interface|trait)\s+&?(\w+)"],
    **dict.fromkeys((".java", ".cs", ".kt", ".swift", ".scala"), _C_LIKE + [r"^\s*(?:\w+\s+)*(?:fun|func|def)\s+(\w+)"]),
    **dict.fromkeys((".c", ".h", ".cpp", ".hpp", ".cc"), _C_LIKE + [r"^[A-Za-z_][\w\s\*&:<>,]*?\b(\w+)\s*\([^;]*$"]),
}
_COMPILED = {ext: [re.compile(p) for p in patterns] for ext, patterns in PATTERNS.items()}
_WORD = re.compile(r"[A-Za-z_]\w{2,}")
_TEST = re.compile(r"(^|/)(tests?|spec|__tests__)/|(^|/)test_|[._]test\.|[._]spec\.|_test\.")

KEEP_SECONDS = 5            # starting up and a request's first call ask for the map several times
_latest = ("", 0.0, "")     # (project, when, map)
_parsed: Dict[str, tuple] = {}      # full path → (stamp, definitions, words)


def _hidden(path: str) -> bool:
    return any(p.startswith(".") or p in SKIP_DIRS for p in path.split("/"))


def _from_git(root: str) -> Optional[List[str]]:
    """Files git knows or would add, so ignored ones are left out. None without git."""
    git = secure_fs.find_program("git")
    if not git:
        return None
    try:
        # fsmonitor off: a project's own git settings must not start a program here
        done = subprocess.run(
            [git, "-c", "core.fsmonitor=false", "ls-files", "-co", "--exclude-standard", "-z"],
            cwd=root, capture_output=True, stdin=subprocess.DEVNULL, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return sorted({f for f in done.stdout.decode("utf-8", "replace").split("\0") if f})


def _from_folders(root: str) -> List[str]:
    found = []
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
        base = os.path.relpath(folder, root).replace("\\", "/")
        found += [n if base == "." else f"{base}/{n}" for n in sorted(names)]
        if len(found) > MAX_FILES * 5:
            break
    return found


def files() -> List[str]:
    """The project's files as relative paths with forward slashes: only what the file tools may read."""
    from ouro import permissions

    root = str(secure_fs.PROJECT_ROOT)
    names = _from_git(root)
    if names is None:
        names = _from_folders(root)
    has_rules = any(rule.kind == "read" for rule in permissions.settings().deny)
    found = []
    for name in names:
        if _hidden(name) or not name.isprintable():
            continue
        try:
            if not os.path.isfile(secure_fs.resolve_path(name)):
                continue
        except (secure_fs.SecurityError, OSError):
            continue
        if has_rules and permissions.decide("read_file", {"file_path": name}).action == "deny":
            continue
        found.append(name)
        if len(found) >= MAX_FILES:
            break
    return found


def _arguments(node) -> str:
    names = [a.arg for a in node.args.posonlyargs + node.args.args if a.arg not in ("self", "cls")]
    if node.args.vararg:
        names.append("*" + node.args.vararg.arg)
    names += [a.arg for a in node.args.kwonlyargs]
    if node.args.kwarg:
        names.append("**" + node.args.kwarg.arg)
    return ", ".join(names)


def _python(source: str) -> List[Tuple[int, str, str]]:
    found = []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            found.append((node.lineno, node.name, f"{node.name}({_arguments(node)})"))
        elif isinstance(node, ast.ClassDef):
            found.append((node.lineno, node.name, f"class {node.name}"))
            for inner in node.body:
                if isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)) and not inner.name.startswith("_"):
                    found.append((inner.lineno, inner.name, f"{node.name}.{inner.name}({_arguments(inner)})"))
    return found


def _definitions(name: str, source: str) -> List[Tuple[int, str, str]]:
    """(line, name, how to show it) for each definition in a file."""
    ext = os.path.splitext(name)[1].lower()
    if ext == ".py":
        try:
            return _python(source)
        except (SyntaxError, ValueError, RecursionError):
            return []
    found = []
    for number, line in enumerate(source.splitlines(), 1):
        if len(line) > 300:         # minified
            continue
        for pattern in _COMPILED.get(ext, ()):
            match = pattern.match(line)
            if match and match.group(1) not in ("if", "for", "while", "switch", "return", "else"):
                found.append((number, match.group(1), match.group(1)))
                break
    return found


def _read(name: str) -> Tuple[list, frozenset]:
    """The definitions in a file and the words it uses, kept until it changes."""
    if os.path.splitext(name)[1].lower() not in (".py", *_COMPILED):
        return [], frozenset()
    try:
        path = secure_fs.resolve_path(name)
        info = os.stat(path)
        stamp = (info.st_mtime_ns, info.st_size)
        known = _parsed.get(path)
        if known and known[0] == stamp:
            return known[1], known[2]
        if info.st_size > MAX_FILE_BYTES:
            return [], frozenset()
        with open(path, encoding="utf-8", errors="replace") as f:
            source = f.read()
    except (OSError, secure_fs.SecurityError):
        return [], frozenset()
    definitions, words = _definitions(name, source), frozenset(_WORD.findall(source))
    _parsed[path] = (stamp, definitions, words)
    return definitions, words


def scan(seconds: Optional[float] = None) -> List[Tuple[str, list]]:
    """Every file with its definitions, the most used first. `seconds` limits the time spent reading."""
    end = time.monotonic() + seconds if seconds else None
    read, uses, defined = {}, Counter(), Counter()
    for name in files():
        if end and time.monotonic() > end:
            read[name] = ([], frozenset())
            continue
        read[name] = _read(name)
        uses.update(read[name][1])
        defined.update({d[1] for d in read[name][0]})

    def score(name):
        definitions, _ = read[name]
        # A name defined here and used in n other files counts n, up to 10. Short
        # names and names defined in several files, such as "run", say less.
        total = sum(min(uses[symbol] - 1, 10) / defined[symbol] ** 2
                    for symbol in {d[1] for d in definitions} if uses[symbol] > 1 and len(symbol) > 3)
        return total * (0.2 if _TEST.search(name) else 1)

    order = sorted(read, key=lambda n: (-score(n), n.count("/"), n))
    return [(name, read[name][0]) for name in order]


def _line(name: str, definitions: list, room: int) -> str:
    labels = [label.partition("(")[0] for _, symbol, label in definitions if not symbol.startswith("_")]
    shown, text = 0, name
    for label in labels:
        piece = (": " if not shown else ", ") + label
        if len(text) + len(piece) > room:
            break
        text += piece
        shown += 1
    left = len(labels) - shown
    return text + (f" (+{left} more)" if left and shown else "")


def for_prompt() -> str:
    """The short map for the system prompt, or "" if it's off or the project is small."""
    if os.getenv("OURO_REPO_MAP", "").strip().lower() == "off":
        return ""
    global _latest
    root, now = str(secure_fs.PROJECT_ROOT), time.monotonic()
    if _latest[0] != root or now - _latest[1] > KEEP_SECONDS:
        text = _short_map()
        _latest = (root, time.monotonic(), text)
    return _latest[2]


def _short_map() -> str:
    found = scan(MAX_SECONDS)
    coded = [(name, definitions) for name, definitions in found if definitions]
    if len(coded) < MIN_FILES:
        return ""
    lines, size = [], 0
    for name, definitions in coded:
        line = _line(name, definitions, 240)
        if size + len(line) > PROMPT_CHARS:
            break
        lines.append(line)
        size += len(line) + 1
    return ("\n\nPROJECT MAP\n"
            f"The {len(lines)} most used of {len(found)} files, with what they define. It is only for orientation: "
            "read the code before you rely on it, and use repo_map to see a folder in detail.\n\n" + "\n".join(lines))


def detail(path: str = ".", limit: int = 10_000) -> str:
    """Files under `path` with their definitions and line numbers."""
    wanted = os.path.relpath(secure_fs.resolve_path(path), secure_fs.PROJECT_ROOT).replace("\\", "/")
    lines, size, left = [], 0, 0
    for name, definitions in scan():
        if wanted != "." and name != wanted and not name.startswith(wanted + "/"):
            continue
        entry = "\n".join([name] + [f"  {line}: {label}" for line, _, label in definitions])
        if size + len(entry) > limit and lines:
            left += 1
            continue
        lines.append(entry)
        size += len(entry) + 1
    if not lines:
        return f"No files found under {path}."
    return "\n".join(lines) + (f"\n... and {left} more files; ask for a smaller folder to see them." if left else "")
