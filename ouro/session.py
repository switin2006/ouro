"""
What the terminal remembers: file changes that /undo can take back, approvals
the user gave with "always", and the conversations of each project.
"""
import json
import os
import secrets
import time
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

from ouro.utils import extend, proof
from ouro.utils.config import Config
from ouro.utils.paths import project_id
from ouro.utils.secure_fs import SecurityError, resolve_path

FILE_TOOLS = ("write_file", "edit_file")


def _read(path: str) -> Optional[bytes]:
    """A file's content, or None if it doesn't exist."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


MAX_CONVERSATIONS = 30          # kept for each project; the oldest are deleted

_current: Optional[Tuple[str, Path]] = None     # (project, file) of the conversation under way


class Conversation(NamedTuple):
    path: Path
    title: str          # the first request
    when: float
    requests: int


def _sessions() -> Optional[Path]:
    if not Config.SESSION_DIR or Config.SESSION_DIR.lower() == "off":
        return None
    return Path(Config.SESSION_DIR)


def _files() -> List[Path]:
    """This project's saved conversations, the newest first."""
    base = _sessions()
    if base is None:
        return []
    found = [*(base / project_id()).glob("*.json"), base / f"{project_id()}.json"]     # the last: from before 0.6
    dated = []
    for path in found:
        try:
            dated.append((path.stat().st_mtime_ns, path.name, path))
        except OSError:
            continue
    return [path for *_, path in sorted(dated, reverse=True)]


def _conversation_file() -> Optional[Path]:
    """Where the conversation under way is saved."""
    global _current
    base = _sessions()
    if base is None:
        return None
    if _current is None or _current[0] != project_id():
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.json"
        _current = (project_id(), base / project_id() / name)
    return _current[1]


def new_conversation() -> None:
    """The next save starts a new file."""
    global _current
    _current = None


def use(path: Path) -> None:
    """Go on saving to this file."""
    global _current
    _current = (project_id(), path)


def is_current(path: Path) -> bool:
    return _current is not None and _current[1] == path


def save_conversation(messages: List[dict], summary: str = "", summarized: int = 0) -> None:
    """
    Keep the conversation (without the system prompt) for `ouro --continue` and
    /resume, with the summary of its first `summarized` messages if there is one.
    """
    path = _conversation_file()
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(
            {"messages": messages, "summary": summary, "summarized": summarized}, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)     # never leaves a half-written file behind
        for old in _files()[MAX_CONVERSATIONS:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass        # not worth interrupting the work for


def last_file() -> Optional[Path]:
    return next(iter(_files()), None)


def load_conversation(path: Optional[Path] = None) -> List[dict]:
    """A saved conversation, by default the last one in this project, or [] if there is none to continue."""
    path = path or last_file()
    try:
        messages = json.loads(path.read_text(encoding="utf-8"))["messages"] if path else []
    except (OSError, ValueError, KeyError, TypeError):
        return []
    valid = isinstance(messages, list) and all(isinstance(m, dict) and m.get("role") for m in messages)
    return messages if valid else []


def load_summary(path: Optional[Path] = None) -> Tuple[str, int]:
    """The summary saved with a conversation and how many messages it covers, or ("", 0)."""
    path = path or last_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
        summary, count, total = data.get("summary"), data.get("summarized"), len(data["messages"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "", 0
    if isinstance(summary, str) and summary and isinstance(count, int) and 0 < count <= total:
        return summary, count
    return "", 0


def conversations() -> List[Conversation]:
    """This project's saved conversations that can be continued, the newest first."""
    found = []
    for path in _files():
        asked = [str(m.get("content") or "") for m in load_conversation(path) if m["role"] == "user"]
        if asked:
            found.append(Conversation(path, extend.without_skills(asked[0]), path.stat().st_mtime, len(asked)))
    return found


def forget_conversation() -> None:
    """Delete the conversation under way."""
    if _current is not None and _current[0] == project_id():
        _current[1].unlink(missing_ok=True)
    new_conversation()


class UndoHistory:
    """
    Copies of files from before Ouro's file tools changed them, one group per request.

    Only write_file and edit_file are covered. What a shell command changes
    can't be known in advance, so it can't be undone here.
    """

    def __init__(self):
        self._requests: List[Dict[str, dict]] = []
        self._current: Dict[str, dict] = {}

    def before_change(self, tool_name: str, args: dict) -> None:
        """Call right before an approved tool runs."""
        if tool_name not in FILE_TOOLS:
            return
        try:
            path = resolve_path(str(args.get("file_path", "")))
            if os.path.isdir(path) or path in self._current:
                return      # the first copy in a request is the one to go back to
            self._current[path] = {"name": str(args["file_path"]), "before": _read(path)}
        except (SecurityError, OSError):
            return          # the tool will refuse or fail on this path as well

    def end_request(self) -> None:
        """Call when a request is over: remember how Ouro left the files."""
        changed = {}
        for path, entry in self._current.items():
            try:
                entry["after"] = _read(path)
            except OSError:
                continue
            if entry["after"] != entry["before"]:
                changed[path] = entry
        if changed:
            self._requests.append(changed)
        self._current = {}

    def undo(self) -> Optional[dict]:
        """
        Take back the last request that changed files.

        Returns {"restored": [...], "deleted": [...], "kept": [...]}, or None
        if there is nothing to undo. A file that was changed again since is
        kept as it is, so later work is never lost.
        """
        if not self._requests:
            return None
        result = {"restored": [], "deleted": [], "kept": []}
        for path, entry in self._requests.pop().items():
            try:
                if _read(path) != entry["after"]:
                    result["kept"].append(entry["name"])
                elif entry["before"] is None:
                    os.remove(path)
                    result["deleted"].append(entry["name"])
                else:
                    with open(path, "wb") as f:
                        f.write(entry["before"])
                    result["restored"].append(entry["name"])
            except OSError:
                result["kept"].append(entry["name"])
        return result

    def count(self) -> int:
        """How many requests can be undone; a checkpoint for /rewind."""
        return len(self._requests)

    def originals(self) -> Dict[str, Optional[bytes]]:
        """Every file changed in this session (and not undone), by project path, with its content from before."""
        found: Dict[str, Optional[bytes]] = {}
        for request in self._requests:
            for path, entry in request.items():
                found.setdefault(os.path.relpath(path, resolve_path(".")).replace("\\", "/"), entry["before"])
        return found

    def undo_to(self, count: int) -> dict:
        """Undo requests, newest first, until `count` are left. Returns what happened, as undo() does."""
        total = {"restored": [], "deleted": [], "kept": []}
        while len(self._requests) > count:
            for key, names in self.undo().items():
                total[key] += [n for n in names if n not in total[key]]
        return total


class Approvals:
    """
    "Always" answers, kept until Ouro is closed.

    For file changes, "always" covers every file change in the project. For
    shell commands it covers only that exact command, so approving a test run
    never approves anything else. For tools of MCP
    servers it covers that one tool. Python snippets are always asked about.
    """

    def __init__(self):
        self.files = False
        self.commands = set()
        self.server_tools = set()

    @staticmethod
    def _command(args: dict) -> tuple:
        return str(args.get("command", "")).strip(), str(args.get("workdir") or ".")

    def allows(self, tool_name: str, args: dict) -> bool:
        if tool_name in FILE_TOOLS:
            return self.files
        if tool_name == "prove_fix":
            if args.get("stage") == "after":    # the command that was allowed for 'before'
                return proof.current.started
            return self._command(args) in self.commands
        return ((tool_name == "bash_tool" and self._command(args) in self.commands)
                or tool_name in self.server_tools)

    def always_means(self, tool_name: str) -> Optional[str]:
        """What "always" would cover for this tool, or None if it isn't offered."""
        if tool_name in FILE_TOOLS:
            return "all file changes"
        if tool_name.startswith("mcp__"):
            return "this tool"
        return "this exact command" if tool_name == "bash_tool" else None

    def remember(self, tool_name: str, args: dict) -> None:
        if tool_name in FILE_TOOLS:
            self.files = True
        elif tool_name.startswith("mcp__"):
            self.server_tools.add(tool_name)
        elif tool_name == "bash_tool":
            self.commands.add(self._command(args))

    def describe(self) -> List[str]:
        found = (["all file changes"] if self.files else []) + sorted(self.server_tools)
        return found + [c if w == "." else f"{c}  (in {w})" for c, w in sorted(self.commands)]

    def clear(self) -> None:
        self.files = False
        self.commands.clear()
        self.server_tools.clear()
