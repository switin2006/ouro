"""
Your own commands, skills and subagents: Markdown files in the project's .ouro/
folder, or next to the .env file to have them in every project.

    commands/fix-issue.md       /fix-issue 12 sends the text, with 12 for $ARGUMENTS
    skills/release/SKILL.md     instructions the model reads when a task needs them
    agents/reviewer.md          a subagent with its own instructions

Each file can start with settings between two --- lines, such as

    ---
    description: Look for slow database queries
    ---

They are only text for the model, like AGENTS.md: nothing in them can run by
itself or change a permission, so a cloned project's files need no trust
question. With the same name, your personal file wins over the project's.
"""
import os
import re
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

from ouro.utils import secure_fs
from ouro.utils.paths import DATA

FOLDER = ".ouro"
KINDS = ("commands", "skills", "agents")
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
MAX_CHARS = 20_000          # of one file
MAX_DESCRIPTION = 300
MAX_LISTED = 30             # skills or agents in the system prompt


class Extra(NamedTuple):
    name: str
    description: str
    text: str
    path: Path
    personal: bool
    settings: Dict[str, str]


def parse(raw: str) -> Tuple[Dict[str, str], str]:
    """The settings between --- lines at the start, and the text after them."""
    lines = raw.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw.strip()
    end = next((n for n, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        return {}, raw.strip()
    settings, key = {}, ""
    for line in lines[1:end]:
        found = re.match(r"([A-Za-z][\w-]*):\s*(.*)$", line)
        if found:
            key = found[1].lower()
            value = found[2].strip()
            settings[key] = "" if value in (">", "|", ">-", "|-") else value.strip("\"'")
        elif key and line[:1].isspace() and line.strip():       # goes on on the next line
            settings[key] = f"{settings[key]} {line.strip()}".strip()
    return settings, "\n".join(lines[end + 1:]).strip()


def _folders() -> List[Tuple[Path, bool]]:
    """(folder, personal), the one that wins last."""
    return [(Path(secure_fs.PROJECT_ROOT) / FOLDER, False), (DATA, True)]


def _read(path: Path, personal: bool) -> str:
    # The file tools can't touch .ouro at all (see secure_fs), so this has its own check for links.
    if not personal and not path.resolve().is_relative_to(Path(secure_fs.PROJECT_ROOT).resolve()):
        raise secure_fs.SecurityError("it is a link that leads out of the project")
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read(MAX_CHARS)


def find(kind: str) -> Tuple[Dict[str, Extra], List[str]]:
    """All commands, skills or agents by name, and what is wrong with the files that can't be used."""
    found: Dict[str, Extra] = {}
    problems: List[str] = []
    for folder, personal in _folders():
        try:
            files = sorted((folder / kind).glob("*/SKILL.md" if kind == "skills" else "*.md"))
        except OSError:
            continue
        for path in files:
            name = (path.parent.name if kind == "skills" else path.stem).lower()
            if not NAME.fullmatch(name):
                problems.append(f"{path}: use only letters, digits, - and _ in the name")
                continue
            try:
                settings, text = parse(_read(path, personal))
            except (OSError, secure_fs.SecurityError) as e:
                problems.append(f"{path}: {e}")
                continue
            if not text:
                problems.append(f"{path}: there is no text in it")
                continue
            description = settings.get("description", "")
            if not description and kind != "commands":
                problems.append(f"{path}: it needs a \"description\" between --- lines, so the model knows when to use it")
                continue
            if kind == "agents" and settings.get("type", "explore") not in ("explore", "general"):
                problems.append(f"{path}: \"type\" must be explore or general")
                continue
            first = next(line for line in text.splitlines() if line.strip()).lstrip("# ")
            found[name] = Extra(name, " ".join((description or first).split())[:MAX_DESCRIPTION], text, path,
                                personal, settings)
    return found, problems


def fill_in(text: str, arguments: str) -> str:
    """Put what the user typed after a command in place of $ARGUMENTS, $1, $2 ..., or at the end."""
    words = arguments.split()
    holes = re.compile(r"\$(ARGUMENTS\b|[1-9](?!\d))")
    if not holes.search(text):
        return f"{text}\n\n{arguments}" if arguments else text

    def value(match):
        if match[1] == "ARGUMENTS":
            return arguments
        n = int(match[1])
        return words[n - 1] if n <= len(words) else ""
    return holes.sub(value, text)


def expand(line: str) -> Optional[str]:
    """The request for "/name arguments", or None if there is no such command or skill."""
    first, _, rest = line.strip().partition(" ")
    name = first[1:].lower()
    if not first.startswith("/") or not NAME.fullmatch(name):
        return None
    command = find("commands")[0].get(name)
    if command:
        return fill_in(command.text, rest.strip())
    if name in find("skills")[0]:
        return f"Use the skill {name!r}: read it with use_skill, then follow it." + (f"\n\n{rest.strip()}" if rest.strip() else "")
    return None


def skill_files(skill: Extra) -> List[str]:
    """The other files in a skill's folder."""
    folder, names = skill.path.parent, []
    for base, folders, files in os.walk(folder):
        folders[:] = sorted(f for f in folders if not f.startswith((".", "__")))
        names += [(Path(base) / f).relative_to(folder).as_posix() for f in sorted(files) if f != "SKILL.md"]
        if len(names) > 50:
            break
    return names[:50]


def read_skill_file(skill: Extra, name: str) -> str:
    """A file from the skill's folder; nothing outside it can be read."""
    folder = skill.path.parent.resolve()
    path = (folder / name).resolve()
    if not path.is_relative_to(folder):
        raise secure_fs.SecurityError(f"{name} is not in the skill's folder")
    return _read(path, skill.personal)


def _listed(kind: str) -> str:
    return "\n".join(f"- {e.name}: {e.description}" for e in list(find(kind)[0].values())[:MAX_LISTED])


def for_prompt(role: str = "main") -> str:
    """What the model has to know: which skills and subagents there are."""
    text = ""
    skills = _listed("skills") if role != "explore" else ""
    if skills:
        text += ("\n\nSKILLS\nInstructions for certain kinds of work. When a task fits one, read it with use_skill "
                 "before you start, and follow it.\n" + skills)
    agents = _listed("agents") if role == "main" else ""
    if agents:
        text += ("\n\nMORE SUBAGENTS\nBesides explore and general, spawn_agent takes these as agent_type:\n" + agents)
    return text
