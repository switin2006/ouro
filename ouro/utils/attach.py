"""
@file in a request: the file's content is sent along with the message.

    explain @src/app.py             the whole file
    explain @src/app.py:10-40       only these lines
    what is in @src/                a list of what the folder defines
    compare @"my notes.txt"         quotes for names with spaces

Only names that exist count, so @decorators, @mentions and mail addresses stay
plain text. The file is read by the read_file tool, so the same files are off
limits and the model may edit it without reading it again.
"""
import json
import os
import re
from typing import List, Tuple

from ouro.utils.secure_fs import SecurityError, resolve_path

MENTION = re.compile(r'(?<![\w@./\\])@(?:"([^"\n]+)"|([^\s"@,;()\[\]{}<>`\']+))')
LINES = re.compile(r"^(.*?):(\d+)(?:-(\d+))?$")
MAX_CHARS = 24_000          # all attachments of a message; the model can read the rest itself


def _find(name: str):
    """(name, first line, last line) if it exists in the project, else None. Raises SecurityError if it's off limits."""
    # Without the end of a sentence first: Windows finds "app.py." as well.
    tries = dict.fromkeys(n for n in (name.rstrip(".:!?"), name) if n)
    for text in tries:
        lines = LINES.match(text)
        for path, first, last in ([(text, 0, 0)] + ([(lines[1], int(lines[2]), int(lines[3] or lines[2]))] if lines else [])):
            if path and os.path.exists(os.path.join(os.getcwd(), path)):
                resolve_path(path)
                return path, first, last
    return None


def expand(message: str) -> Tuple[str, List[str], List[str]]:
    """The message with the mentioned files added, the names attached, and problems to show the user."""
    from ouro import permissions, tool_registry

    parts, attached, problems, seen, room = [], [], [], set(), MAX_CHARS
    for match in MENTION.finditer(message):
        name = match.group(1) or match.group(2)
        try:
            found = _find(name)
        except SecurityError as e:
            problems.append(f"@{name} was not attached: {e}")
            continue
        except (OSError, ValueError):
            continue
        if not found or found in seen:
            continue
        seen.add(found)
        path, first, last = found
        folder = os.path.isdir(resolve_path(path))
        tool, args = ("repo_map", {"path": path}) if folder else ("read_file", {"file_path": path})
        if first and not folder:
            args.update(offset=max(0, first - 1), limit=max(1, last - first + 1))
        if permissions.decide(tool, args).action == "deny":
            problems.append(f"@{path} was not attached: one of your deny rules covers it")
            continue
        if room <= 0:
            problems.append(f"@{path} was not attached: the files before it already fill the message")
            continue
        data = json.loads(tool_registry.get_tool_map()[tool](**args))
        if data.get("status") != "success":
            problems.append(f"@{path} was not attached: {data.get('error')}")
            continue
        text = data["output"]
        if len(text) > room:
            text = text[:room] + f"\n[cut here; use {tool} to see the rest of {path}]"
            problems.append(f"@{path} is long, so only its start was attached")
        room -= len(text)
        parts.append(text if not folder else f"<folder path='{path}'>\n{text}\n</folder>")
        attached.append(path)
    if parts:
        message += "\n\n[Attached by the user with @]\n" + "\n\n".join(parts)
    return message, attached, problems
