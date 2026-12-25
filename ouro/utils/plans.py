"""
Plans from plan mode, saved as Markdown files next to the .env file, one folder
per project: plans/<project>/<date and time>-<title>.md

Saving them means that you can edit a plan before you accept it, look at it
again, or carry it out another day. An accepted plan also stays in the system
prompt until the request that carries it out is done, so summarizing a long
conversation can't lose it.
"""
import re
import threading
import time
from pathlib import Path
from typing import List, Optional

from ouro.utils.paths import DATA, project_id

MAX_CHARS = 8_000       # of a plan in the system prompt

_lock = threading.Lock()
_draft: Optional[Path] = None       # the plan being worked on; a new version replaces it
_active = ""                        # the accepted plan while it is carried out


def folder() -> Path:
    return DATA / "plans" / project_id()


def _title(plan: str) -> str:
    """A short file name from the plan's first line with words in it."""
    line = next((line for line in plan.splitlines() if re.search(r"\w", line)), "")
    words = re.findall(r"[a-z0-9]+", line.lower())
    return "-".join(words)[:40].strip("-") or "plan"


def save(plan: str) -> Optional[Path]:
    """Keep a plan; a revised one replaces the version before it. None if it can't be written."""
    global _draft
    with _lock:
        try:
            if _draft is None:
                folder().mkdir(parents=True, exist_ok=True)
                name, n = f"{time.strftime('%Y%m%d-%H%M%S')}-{_title(plan)}", 1
                _draft = folder() / f"{name}.md"
                while _draft.exists():
                    n += 1
                    _draft = folder() / f"{name}-{n}.md"
            _draft.write_text(plan.strip() + "\n", encoding="utf-8")
        except OSError:
            _draft = None
        return _draft


def draft() -> Optional[Path]:
    """The file of the plan that is being worked on."""
    return _draft


def read(path: Optional[Path]) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip() if path else ""
    except OSError:
        return ""


def saved() -> List[Path]:
    """This project's plans, the newest first."""
    try:
        return sorted(folder().glob("*.md"), reverse=True)
    except OSError:
        return []


def accept(plan: str) -> None:
    """The user agreed: remember the plan until it is carried out."""
    global _active, _draft
    with _lock:
        _active, _draft = plan.strip(), None


def finish() -> None:
    """The request that carried out the plan has its answer."""
    global _active
    with _lock:
        _active = ""


def clear() -> None:
    """A new conversation."""
    global _active, _draft
    with _lock:
        _active, _draft = "", None


def for_prompt() -> str:
    if not _active:
        return ""
    text = _active if len(_active) <= MAX_CHARS else _active[:MAX_CHARS] + "\n[cut here]"
    return ("\n\nTHE ACCEPTED PLAN\n"
            "The user accepted this plan, and you are carrying it out. Follow it. If something in it turns out to be "
            "wrong, do what works and say so in your summary.\n\n" + text)
