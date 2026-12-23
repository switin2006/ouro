"""
Which files the model has read, so it doesn't edit code it hasn't seen.

An edit is refused when the model never read the file in this conversation,
or when the file changed since it last read or wrote it: through a command,
the user, or /undo. The model is then told to read the file again. New files
can always be created.

The check runs before the user is asked to approve the change, so nobody
approves an edit that can't work.
"""
import os
import threading
from typing import Dict, Optional, Tuple

_seen: Dict[str, Tuple[int, int]] = {}      # full path → (modification time, size) when last seen
_lock = threading.Lock()


def _stamp(path: str) -> Optional[Tuple[int, int]]:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _key(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def seen(path: str) -> None:
    """The model has the file's current content: it read it, or wrote it."""
    stamp = _stamp(path)
    with _lock:
        if stamp:
            _seen[_key(path)] = stamp
        else:
            _seen.pop(_key(path), None)


def problem(path: str, shown_as: str) -> Optional[str]:
    """Why the model may not change this file now, or None if it may."""
    stamp = _stamp(path)
    if stamp is None or not os.path.isfile(path):
        return None                                     # a new file, or not a file: the tool decides
    with _lock:
        last = _seen.get(_key(path))
    if last is None:
        return (f"{shown_as} has not been read in this conversation, so nothing was changed. "
                "Read it with read_file first, then make the change.")
    if last != stamp:
        return (f"{shown_as} changed since you last read it, so nothing was changed. "
                "Read it again with read_file, then make the change.")
    return None


def forget() -> None:
    """A new conversation: nothing has been read yet."""
    with _lock:
        _seen.clear()
