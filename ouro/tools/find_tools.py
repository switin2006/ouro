import json

from ouro.utils import mcp
from ouro.utils.schema_helper import tool


@tool
def find_tools(query: str) -> str:
    """
    Finds tools of the connected servers by what they do. Your instructions list
    the servers. The tools it returns can be called from your next step on.

    :param query: A few words for what you need, such as 'create issue', or a tool's name.
    """
    found = mcp.find(str(query))
    if not found:
        message = f"No tool fits {query!r}. Try other words, or a name from the list in your instructions."
        return json.dumps({"status": "failed", "error": message, "output": message})
    lines = [f"- {t.full_name}: {' '.join(t.description.split())[:200]}" for t in found]
    return json.dumps({"status": "success", "output": "You can now call:\n" + "\n".join(lines)})
