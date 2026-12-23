"""
The model's to-do list for the current conversation (tools/todo.py writes it).

It lives here, not in the tool's module, because tools are reloaded when an
agent starts, and that would forget the list.
"""
import threading
from typing import List, Optional

STATUSES = ("pending", "in_progress", "completed")
MARKS = {"pending": "☐", "in_progress": "◉", "completed": "☑"}
OPEN_NOTE = (
    "[Ouro] Your to-do list still has open items: {items}. Finish them, or update the list with todo_write "
    "(mark what is done, and remove what is no longer needed) before you give your final answer."
)

_items: List[dict] = []
_changes = 0                    # how often the list was written; tells a request whether it touched the list
_lock = threading.Lock()


def check(todos) -> Optional[str]:
    """What is wrong with a new list, or None."""
    if not isinstance(todos, list):
        return "todos must be a list of items, each with 'content' and 'status'."
    for n, item in enumerate(todos, 1):
        if not isinstance(item, dict) or not str(item.get("content", "")).strip():
            return f"item {n} needs 'content': a short description of the step."
        if item.get("status") not in STATUSES:
            return f"item {n} has status {item.get('status')!r}; use one of: {', '.join(STATUSES)}."
    if sum(item["status"] == "in_progress" for item in todos) > 1:
        return "only one item can be in_progress at a time."
    return None


def write(todos: List[dict]) -> None:
    global _changes
    with _lock:
        _items[:] = [{"content": str(i["content"]).strip(), "status": i["status"]} for i in todos]
        _changes += 1


def items() -> List[dict]:
    with _lock:
        return [dict(i) for i in _items]


def changes() -> int:
    with _lock:
        return _changes


def open_items() -> List[str]:
    with _lock:
        return [i["content"] for i in _items if i["status"] != "completed"]


def render(todos: List[dict]) -> str:
    """The list as the user and the model see it."""
    if not todos:
        return "The to-do list is empty."
    return "\n".join(f"{MARKS[i['status']]} {i['content']}" for i in todos)


def clear() -> None:
    with _lock:
        _items.clear()
