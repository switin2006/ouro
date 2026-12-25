"""
What the terminal remembers: file changes that /undo can take back, approvals
the user gave with "always", and the last conversation of each project.
"""
import json
import os
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ouro.utils import proof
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


def _conversation_file() -> Optional[Path]:
    if not Config.SESSION_DIR or Config.SESSION_DIR.lower() == "off":
        return None
    return Path(Config.SESSION_DIR) / f"{project_id()}.json"


def save_conversation(messages: List[dict], summary: str = "", summarized: int = 0) -> None:
    """
    Keep this project's conversation (without the system prompt) for `ouro --continue`,
    with the summary of its first `summarized` messages if there is one.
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
    except OSError:
        pass        # not worth interrupting the work for


def load_conversation() -> List[dict]:
    """The last conversation in this project, or [] if there is none to continue."""
    path = _conversation_file()
    try:
        messages = json.loads(path.read_text(encoding="utf-8"))["messages"] if path else []
    except (OSError, ValueError, KeyError, TypeError):
        return []
    valid = isinstance(messages, list) and all(isinstance(m, dict) and m.get("role") for m in messages)
    return messages if valid else []


def load_summary() -> Tuple[str, int]:
    """The summary saved with the last conversation and how many messages it covers, or ("", 0)."""
    path = _conversation_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path else {}
        summary, count, total = data.get("summary"), data.get("summarized"), len(data["messages"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "", 0
    if isinstance(summary, str) and summary and isinstance(count, int) and 0 < count <= total:
        return summary, count
    return "", 0


def forget_conversation() -> None:
    path = _conversation_file()
    if path:
        path.unlink(missing_ok=True)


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
    never approves anything else. Python snippets are always asked about.
    """

    def __init__(self):
        self.files = False
        self.commands = set()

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
        return tool_name == "bash_tool" and self._command(args) in self.commands

    def always_means(self, tool_name: str) -> Optional[str]:
        """What "always" would cover for this tool, or None if it isn't offered."""
        if tool_name in FILE_TOOLS:
            return "all file changes"
        return "this exact command" if tool_name == "bash_tool" else None

    def remember(self, tool_name: str, args: dict) -> None:
        if tool_name in FILE_TOOLS:
            self.files = True
        elif tool_name == "bash_tool":
            self.commands.add(self._command(args))

    def describe(self) -> List[str]:
        found = ["all file changes"] if self.files else []
        return found + [c if w == "." else f"{c}  (in {w})" for c, w in sorted(self.commands)]

    def clear(self) -> None:
        self.files = False
        self.commands.clear()
