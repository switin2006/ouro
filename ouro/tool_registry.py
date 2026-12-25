import os
import json
import importlib
import inspect
import sys
import logging
import threading
from typing import List, Dict, Callable, Any

logger = logging.getLogger(__name__)

_root_dir = os.path.dirname(os.path.abspath(__file__))
TOOLS_DIR = os.path.join(_root_dir, "tools")

_TOOL_CACHE = {
    "schemas": [],      # List of JSON schemas
    "map": {},          # Dict of {name: function}
    "is_loaded": False  # Flag to prevent re-loading
}

def _scan_and_load_tools(force_reload: bool = False):
    """
    Internal Helper:
    1. Walks the tools directory.
    2. Imports/Reloads modules.
    3. Extracts functions with @tool decorators (or .schema attributes).
    4. Populates the global cache in a single pass.
    """
    global _TOOL_CACHE

    # 1. Return immediately if already loaded and no refresh requested
    if _TOOL_CACHE["is_loaded"] and not force_reload:
        return

    # 2. Reset Cache (not loaded/refresh case)
    temp_map = {}
    temp_schemas = []
    
    # 3. Walk the tools directory only once
    for root, _, files in os.walk(TOOLS_DIR):
        for file in files:
            if file.endswith(".py") and not file.startswith("__"):
                # Calculate module path (e.g., "tools.file_ops")
                rel_path = os.path.relpath(os.path.join(root, file), _root_dir)
                module_path = "ouro." + rel_path.replace(os.sep, ".").replace(".py", "")

                try:
                    # Import or Reload logic
                    if module_path in sys.modules and force_reload:
                        module = importlib.reload(sys.modules[module_path])
                    else:
                        module = importlib.import_module(module_path)

                    # 4. Inspect Module (Memory Operation)
                    for _, obj in inspect.getmembers(module):
                        if inspect.isfunction(obj) and hasattr(obj, "schema"):
                            # Validate schema has a name
                            func_name = obj.schema.get("function", {}).get("name")
                            if func_name:
                                temp_map[func_name] = obj
                                temp_schemas.append(obj.schema)
                                
                except Exception as e:
                    logger.error(f"Failed to load tool '{module_path}': {e}")

    # 5. Update State
    _TOOL_CACHE["map"] = temp_map
    _TOOL_CACHE["schemas"] = temp_schemas
    _TOOL_CACHE["is_loaded"] = True
    logger.info(f"Tool Registry loaded {len(temp_schemas)} tools.")

def get_all_tool_schemas(refresh: bool = False) -> List[Dict[str, Any]]:
    """
    Returns a list of JSON schemas for the LLM.
    Use refresh=True to force a disk re-scan (useful in dev).
    """
    _scan_and_load_tools(force_reload=refresh)
    return _TOOL_CACHE["schemas"]

def get_tool_map(refresh: bool = False) -> Dict[str, Callable]:
    """
    Returns a dict { 'func_name': python_function } for execution.
    """
    _scan_and_load_tools(force_reload=refresh)
    return _TOOL_CACHE["map"]

def get_agent_tool_schemas(exclude=(), refresh: bool = False) -> List[Dict[str, Any]]:
    """Schemas the model is offered: every tool except those excluded or disabled in config."""
    from ouro.utils.config import Config

    # Tools of MCP servers aren't in this list: they come and go, see AgentCore._follow_mode.
    hidden = set(exclude) | set(Config.DISABLED_TOOLS)
    return [
        s for s in get_all_tool_schemas(refresh=refresh)
        if s.get("function", {}).get("name") not in hidden
    ]

# Tools that can change files, run code or save notes. Every call needs the user's approval.
CONFIRM_TOOLS = {"write_file", "edit_file", "bash_tool", "code_exec", "prove_fix", "remember"}

_approver = None
_approval_lock = threading.Lock()   # one prompt at a time across parallel calls
_change_listener = None

def set_approver(approver: Callable[[str, dict], bool]) -> None:
    """Register the UI callback that asks the user to approve a tool call."""
    global _approver
    _approver = approver


def set_change_listener(listener) -> None:
    """Register a callback run right before any allowed change, however it was allowed (for /undo)."""
    global _change_listener
    _change_listener = listener


_plan_handler = None

def set_plan_handler(handler) -> None:
    """Register the UI callback that shows a plan and asks whether to carry it out."""
    global _plan_handler
    _plan_handler = handler


def ask_about_plan(plan: str):
    """(mode to switch to, feedback) from the user, or None when nobody can answer."""
    if _plan_handler is None:
        return None
    with _approval_lock:
        return _plan_handler(plan)


_question_handler = None

def set_question_handler(handler: Callable[[List[str]], List[str]]) -> None:
    """Register the UI callback that asks the user questions for question_tool."""
    global _question_handler
    _question_handler = handler


def ask_user(questions: List[str]):
    """Ask through the registered UI. Returns None when no user is available."""
    if _question_handler is None:
        return None
    with _approval_lock:
        return _question_handler(questions)


# ──────────────────────────────────────────────────────────────
#  What the model sees
# ──────────────────────────────────────────────────────────────

def shorten(text: str, limit: int) -> str:
    """Keep the start and end of long text, with a note on what was cut."""
    if len(text) <= limit:
        return text
    head = int(limit * 0.6)
    tail = limit - head
    cut = len(text) - head - tail
    return (
        text[:head]
        + f"\n\n... [{cut} characters omitted. Narrow the command or read a smaller range to see them.] ...\n\n"
        + text[-tail:]
    )


def format_for_model(tool_name: str, raw: str, limit: int = None) -> str:
    """
    Turn a tool's JSON result into plain text for the model.

    Tools return JSON so the CLI can show badges and diffs. The model reads
    better from plain text: no escaped newlines, no duplicated fields.
    """
    from ouro.utils.config import Config

    limit = limit or Config.MAX_TOOL_OUTPUT_CHARS
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return shorten(str(raw), limit)
    if not isinstance(data, dict):
        return shorten(str(raw), limit)

    error = data.get("error")
    if "exit_code" in data and ("stdout" in data or "stderr" in data):
        parts = [f"exit code: {data.get('exit_code')}"]
        if error:
            parts.append(f"error: {error}")
        if data.get("stdout"):
            parts.append(f"stdout:\n{data['stdout']}")
        if data.get("stderr"):
            parts.append(f"stderr:\n{data['stderr']}")
        if not data.get("stdout") and not data.get("stderr"):
            parts.append("(no output)")
        text = "\n".join(parts)
    elif data.get("output"):
        text = str(data["output"])
        if error and str(error) not in text:
            text = f"Error: {error}\n{text}"
    elif error:
        text = f"Error: {error}"
    else:
        lines = []
        for key, value in data.items():
            if key in ("raw_content", "hooks_failed") or value in (None, "", [], {}):
                continue
            if isinstance(value, str) and "\n" in value:
                lines.append(f"{key}:\n{value}")
            else:
                lines.append(f"{key}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}")
        text = "\n".join(lines) or "(no output)"
    if data.get("hooks_failed") and data["hooks_failed"] not in text:
        text += f"\n\n{data['hooks_failed']}"
    return shorten(text, limit)

def _unread(file_path) -> str:
    """Why an edit to this file is refused before it runs, or ""."""
    from ouro.utils import file_state
    from ouro.utils.secure_fs import SecurityError, resolve_path

    if not isinstance(file_path, str) or not file_path:
        return ""
    try:
        return file_state.problem(resolve_path(file_path), file_path) or ""
    except (SecurityError, OSError):
        return ""       # the tool itself reports a bad path


def _path_of(tool_args: dict) -> str:
    from ouro.utils.secure_fs import SecurityError, resolve_path

    try:
        return resolve_path(str(tool_args.get("file_path") or ""))
    except (SecurityError, OSError):
        return ""


def _checked(raw: str, path: str, name: str) -> str:
    """The result of a file change, with the problems it caused added for the model and the terminal."""
    from ouro.utils import checks

    try:
        data = json.loads(raw)
    except ValueError:
        return raw
    if data.get("status") != "success":
        return raw
    found = checks.after_edit(path, name)
    if not found:
        return raw
    data["checks"] = found
    data["output"] = f"{data.get('output', '')}{checks.for_model(name, found)}"
    return json.dumps(data)


def _after_hooks(raw: str, tool_name: str, tool_args: dict) -> str:
    """Run the after_tool hooks; what a failing one says is added for the model and the terminal."""
    from ouro.utils import hooks

    failed = hooks.failures(hooks.fire("after_tool", tool_name, tool_args, result=raw[:20_000]))
    if not failed:
        return raw
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return f"{raw}\n\n{failed}"
    data["hooks_failed"] = failed
    return json.dumps(data)


def execute_tool_call(tool_name: str, tool_args: dict) -> str:
    """
    Safely executes a tool by name with the provided arguments.
    Handles 'Tool Not Found' and internal tool errors gracefully.
    
    Returns:
        str: The output of the tool, or an error message context for the LLM.
    """
    # 1. Load the map (uses cache)
    tool_map = get_tool_map()
    
    # 2. Check if tool exists
    from ouro.utils import mcp
    if tool_name not in tool_map and not (mcp.is_mcp(tool_name) and tool_name in mcp.tools()):
        return f"Error: Tool '{tool_name}' not found. Please use one of the provided tools."
    
    # Before anyone is asked: an edit to a file the model hasn't read can't be right.
    if tool_name in ("edit_file", "write_file"):
        refused = _unread(tool_args.get("file_path"))
        if refused:
            return json.dumps({"status": "failed", "error": refused, "output": refused})

    # Gate here so the main agent and subagents share one check: the mode and
    # the rules first (permissions.py), then the user. With no one to ask, it's a no.
    from ouro import permissions
    from ouro.utils import checks, hooks
    decision = permissions.decide(tool_name, tool_args if isinstance(tool_args, dict) else {})
    if decision.action == "deny":
        return json.dumps({"status": "failed", "error": decision.reason, "output": decision.reason})
    stopped = hooks.failures(hooks.fire("before_tool", tool_name, tool_args))
    if stopped:
        return json.dumps({"status": "failed", "error": f"Not done. {stopped}", "output": f"Not done. {stopped}",
                           "hooks_failed": stopped})
    if decision.action == "ask":
        with _approval_lock:
            approved = _approver is not None and _approver(tool_name, tool_args) is True
        if not approved:
            return json.dumps({"status": "failed", "error": "User rejected this tool call."})
    if tool_name in CONFIRM_TOOLS and _change_listener is not None:
        _change_listener(tool_name, tool_args)

    changes = _path_of(tool_args) if tool_name in ("edit_file", "write_file") else ""
    if changes:
        checks.before_edit(changes)

    # 3. Get the function
    func = tool_map.get(tool_name)
    
    # 4. Safe Execution
    try:
        # Convert args to string for logging (truncate if too long)
        arg_preview = str(tool_args)[:100]
        logger.info(f"Executing {tool_name} with args: {arg_preview}...")
        
        # Execute
        result = func(**tool_args) if func else mcp.call(tool_name, tool_args)
        
        raw = _checked(str(result), changes, str(tool_args.get("file_path"))) if changes else str(result)
        return _after_hooks(raw, tool_name, tool_args)
        
    except TypeError as e:
        # Catch argument mismatches (e.g., missing required args)
        return f"Error executing '{tool_name}': Invalid arguments provided. Details: {e}"
    except Exception as e:
        # Catch internal tool logic errors
        return f"Error inside tool '{tool_name}': {e}"