import json
from typing import List

from ouro.utils import todos as todo_list
from ouro.utils.schema_helper import tool


@tool
def todo_write(todos: List[dict]) -> str:
    """
    Writes your to-do list for the current task. The user sees it as a checklist.

    Use it for work with three or more steps, or when the user gives you several
    things to do. Skip it for small, one-step requests.

    RULES:
    1. Send the whole list every time; it replaces the previous one.
    2. Mark an item in_progress before you start it, and completed as soon as it
       is done. Only one item is in_progress at a time.
    3. Add items you discover along the way, and remove ones that turn out to be
       unnecessary. Mark an item completed only when it is really done and verified.

    :param todos: The full list, in order. Each item: {"content": "short imperative step", "status": "pending" | "in_progress" | "completed"}.
    """
    problem = todo_list.check(todos)
    if problem:
        return json.dumps({"status": "failed", "error": problem, "output": f"The list was not saved: {problem}"})
    todo_list.write(todos)
    items = todo_list.items()
    left = sum(i["status"] != "completed" for i in items)
    return json.dumps({
        "status": "success",
        "todos": items,
        "output": f"{todo_list.render(items)}\n({left} of {len(items)} still open)",
    })


# Describe the items fully: the decorator only knows "a list of objects".
todo_write.schema["function"]["parameters"]["properties"]["todos"]["items"] = {
    "type": "object",
    "properties": {
        "content": {"type": "string", "description": "A short imperative step, such as 'Add the --verbose flag'."},
        "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]},
    },
    "required": ["content", "status"],
}
