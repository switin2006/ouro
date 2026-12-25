import json
from typing import Literal

from ouro.utils import notes
from ouro.utils.schema_helper import tool


@tool
def remember(fact: str, scope: Literal["project", "personal"] = "project") -> str:
    """
    Saves one short fact for all later conversations. The user is asked first.

    Use it when the user asks you to remember something, or corrects you in a way
    that will matter again, such as a command to use or a style to follow. Don't
    save what the code or AGENTS.md already says, details of the current task, or
    anything secret such as passwords and keys.

    :param fact: One fact that makes sense on its own, such as "Run tests with `make test`, not pytest".
    :param scope: "project" for this project only, or "personal" for a wish of the user that holds in every project.
    """
    try:
        new = notes.remember(fact, scope)
    except (ValueError, OSError) as e:
        return json.dumps({"status": "failed", "error": f"Not saved: {e}"})
    return json.dumps({"status": "success", "output": "Saved for later conversations." if new else "That was already saved."})
