"""
What the terminal remembers during a session: file changes that /undo can take back.
"""
import os
from typing import Dict, List, Optional

from utils.secure_fs import SecurityError, resolve_path

FILE_TOOLS = ("write_file", "edit_file")


def _read(path: str) -> Optional[bytes]:
    """A file's content, or None if it doesn't exist."""
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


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
