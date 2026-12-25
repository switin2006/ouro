"""
What Ouro remembers between conversations: short facts, one per line.

    personal   notes.md              yours, for every project
    project    memory/<project>.md   for this project only, on this computer

Both files are next to the .env file, never inside the project, so nothing
private ends up in git. You can edit them by hand. What a whole team should
know belongs in the project's AGENTS.md instead.

Notes are added by you (/remember) or by the model through the `remember`
tool, which asks you first: a note reaches every later conversation, so text
from a web page or a file must not get in unseen.
"""
import os
from pathlib import Path
from typing import List

from ouro.utils.paths import DATA, project_id

SCOPES = ("project", "personal")
MAX_FACT_CHARS = 500
MAX_CHARS = 4_000       # of each file, in the prompt


def file(scope: str) -> Path:
    if scope not in SCOPES:
        raise ValueError(f"unknown scope {scope!r}; use one of {', '.join(SCOPES)}")
    return DATA / "notes.md" if scope == "personal" else DATA / "memory" / f"{project_id()}.md"


def _lines(scope: str) -> List[str]:
    try:
        return file(scope).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def _is_fact(line: str) -> bool:
    return line.startswith("- ") and bool(line[2:].strip())


def facts(scope: str) -> List[str]:
    """The remembered facts: the lines that start with "- "."""
    return [line[2:].strip() for line in _lines(scope) if _is_fact(line)]


def _save(scope: str, lines: List[str]) -> None:
    path = file(scope)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text("\n".join(lines) + "\n" if lines else "", encoding="utf-8")
    os.replace(temporary, path)


def remember(fact: str, scope: str = "project") -> bool:
    """Save a fact. Returns False if it was already there; raises ValueError if it can't be saved."""
    fact = " ".join(str(fact).split())
    if not fact:
        raise ValueError("there is nothing to remember")
    if len(fact) > MAX_FACT_CHARS:
        raise ValueError(f"a note can have at most {MAX_FACT_CHARS} characters; keep it to one fact")
    lines = _lines(scope)
    if fact.lower() in (known.lower() for known in facts(scope)):
        return False
    if not lines:
        title = "Personal notes" if scope == "personal" else f"Notes about {os.getcwd()}"
        lines = [f"# {title}", ""]
    _save(scope, lines + [f"- {fact}"])
    return True


def forget(scope: str, number: int) -> str:
    """Remove the fact with this number (from 1) and return it."""
    lines = _lines(scope)
    places = [i for i, line in enumerate(lines) if _is_fact(line)]
    if not 1 <= number <= len(places):
        raise ValueError(f"there is no {scope} note {number}")
    removed = lines.pop(places[number - 1])
    _save(scope, lines)
    return removed[2:].strip()


def text(scope: str) -> str:
    """The whole file for the prompt, without its title, or "" if there are no notes."""
    lines = [line for line in _lines(scope) if not line.startswith("# ")]
    found = "\n".join(lines).strip()
    if len(found) > MAX_CHARS:
        found = "[older notes left out]\n" + found[-MAX_CHARS:].partition("\n")[2]
    return found


def for_prompt() -> str:
    parts = [(title, text(scope)) for title, scope in (
        ("The user's own notes, for every project:", "personal"), ("About this project:", "project"))]
    found = "\n\n".join(f"{title}\n{body}" for title, body in parts if body)
    if not found:
        return ""
    return ("\n\nREMEMBERED FROM EARLIER\n"
            "These may be outdated: if the code says otherwise, trust the code. The user's request comes first.\n\n" + found)
