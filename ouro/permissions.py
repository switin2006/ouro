"""
What Ouro may do without asking: a permission mode, plus rules in settings files.

Modes
    default       reading is free; file changes and commands ask first
    accept-edits  file changes go through; commands still ask
    plan          read-only: Ouro explores and proposes a plan, changes are refused
    bypass        everything goes through, except deny rules (only for projects you trust)

Rules, in settings.json under "permissions" ("allow", "ask", "deny"):
    Bash(pytest*)         a command matching the pattern (* is a wildcard)
    Edit(src/**)          a file change under src/ (edit_file and write_file)
    Read(secrets/**)      reading or searching there
    Python                running Python snippets (code_exec)
    Remember              saving notes for later conversations
    WebFetch(github.com)  fetching pages from that site
    Mcp(github)           every tool of that MCP server; Mcp(github__get_*) for some
    Bash, Edit, Read ...  the name alone covers every use

The order: deny rules, then plan mode, then ask rules, then what is free
anyway (reading), then the mode and allow rules. Anything left asks.

Settings are read from three files, later ones adding to earlier ones, and
the last one that names a mode wins:
    ~/.ouro/settings.json             yours, for every project
    .ouro/settings.json               the project's, can be shared in git
    .ouro/settings.local.json         yours, for this project only
MCP servers can also be in the project's .mcp.json, which other agents use too.

Allow rules, a freer mode, hooks, check commands and MCP servers in the project's files only
count after the user agreed to them (trust()), and again after every change.

Ouro's file tools can't reach hidden folders such as .ouro, so the model
can't change its own permissions.
"""
import fnmatch
import hashlib
import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from ouro.utils.paths import DATA

MODES = ("default", "accept-edits", "plan", "bypass")
CYCLE = ("default", "accept-edits", "plan")      # what Shift+Tab steps through; bypass only on request
DESCRIBE = {
    "default": "asks before file changes and commands",
    "accept-edits": "file changes go through, commands still ask",
    "plan": "read-only: explores and proposes a plan first",
    "bypass": "everything goes through except deny rules",
}

FILE_TOOLS = frozenset({"write_file", "edit_file"})
CHANGE_TOOLS = frozenset({"write_file", "edit_file", "bash_tool", "code_exec", "prove_fix", "remember"})
KINDS = {
    "bash": {"bash_tool", "prove_fix"},
    "edit": set(FILE_TOOLS),
    "read": {"read_file", "grep_tool", "glob_tool", "list_files", "repo_map"},
    "python": {"code_exec"},
    "webfetch": {"fetch_url"},
    "websearch": {"web_search"},
    "remember": {"remember"},
    "mcp": set(),               # by their prefix, see _covers()
}
NO_PATTERN = ("python", "websearch", "remember")
CHAINING = re.compile(r"[;&|`\n<>]|\$\(")       # a command that does more than one thing
PLAN_REFUSAL = ("Plan mode is on, so nothing was changed: you can only read and search now. "
                "When your plan is ready, call exit_plan_mode with it.")


@dataclass
class Rule:
    text: str           # as written, for messages
    kind: str           # a key of KINDS
    pattern: str        # "" covers every use
    source: str         # the file it came from


@dataclass
class Hook:
    event: str              # see utils/hooks.py
    rule: Optional[Rule]    # which tool calls; None for all
    run: str                # the command
    source: str


@dataclass
class Settings:
    mode: Optional[str] = None
    allow: List[Rule] = field(default_factory=list)
    ask: List[Rule] = field(default_factory=list)
    deny: List[Rule] = field(default_factory=list)
    checks: Dict[str, str] = field(default_factory=dict)        # file pattern → command, see utils/checks.py
    check_files: bool = True
    hooks: List[Hook] = field(default_factory=list)
    servers: Dict[str, dict] = field(default_factory=dict)      # MCP servers, see utils/mcp.py
    untrusted: List[str] = field(default_factory=list)          # settings that wait for the user's trust
    waiting: Dict[str, str] = field(default_factory=dict)       # their files → a hash of the content shown
    problems: List[str] = field(default_factory=list)


@dataclass
class Decision:
    action: str         # "allow", "ask" or "deny"
    reason: str = ""


def settings_files() -> List[Path]:
    project = Path(os.getcwd()) / ".ouro"
    return [DATA / "settings.json", project / "settings.json", project / "settings.local.json",
            Path(os.getcwd()) / ".mcp.json"]


def parse_rule(text: str, source: str) -> Rule:
    found = re.fullmatch(r"\s*([A-Za-z]+)\s*(?:\((.*)\))?\s*", str(text))
    if not found or found.group(1).lower() not in KINDS:
        raise ValueError(f"{text!r} is not a rule; they look like Bash(pytest*) or Edit(src/**)")
    pattern = (found.group(2) or "").strip()
    if pattern not in ("", "*", "**") and found.group(1).lower() in NO_PATTERN:
        raise ValueError(f"{text!r}: {found.group(1)} takes no pattern")      # else it would cover every use
    return Rule(str(text).strip(), found.group(1).lower(), "" if pattern in ("*", "**") else pattern, source)


def _hooks(data, source: str, problems: List[str]) -> List[Hook]:
    """The "hooks" part of a settings file."""
    from ouro.utils.hooks import EVENTS

    if not isinstance(data, dict):
        problems.append(f"{source}: \"hooks\" must be an object")
        return []
    found = []
    for event, entries in data.items():
        if event not in EVENTS:
            problems.append(f"{source}: unknown hook {event!r}; use one of {', '.join(EVENTS)}")
            continue
        for entry in entries if isinstance(entries, list) else [entries]:
            entry = {"run": entry} if isinstance(entry, str) else entry
            command = entry.get("run") if isinstance(entry, dict) else None
            if not isinstance(command, str) or not command.strip():
                problems.append(f"{source}: a {event} hook needs \"run\": the command")
                continue
            try:
                rule = parse_rule(entry["match"], source) if entry.get("match") else None
            except ValueError as e:         # without its rule it would run for everything
                problems.append(f"{source}: {e}")
                continue
            if rule and not event.endswith("_tool"):
                problems.append(f"{source}: a {event} hook can't have a \"match\"")
                continue
            found.append(Hook(event, rule, command.strip(), source))
    return found


def _servers(data: dict, path: Path, settings: Settings, allowed) -> None:
    """The "mcpServers" part of a settings file. With the same name, the file read first wins: yours."""
    from ouro.utils import mcp

    configs = data.get("mcpServers", {})
    if not isinstance(configs, dict):
        settings.problems.append(f"{path}: \"mcpServers\" must be an object")
        return
    for name, config in configs.items():
        problem = mcp.problem_with(name, config)
        if problem:
            settings.problems.append(f"{path}: {name}: {problem}")
        elif name in settings.servers or config.get("disabled") is True:
            continue
        elif allowed(mcp.describe(name, config)):
            settings.servers[name] = config


def _trusted() -> Dict[str, str]:
    """Project settings files the user trusts, with a hash of the content they saw."""
    try:
        data = json.loads((DATA / "trusted.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def trust(settings: Settings) -> None:
    """The user agreed to the settings in `settings.untrusted`. Changed files need a new yes."""
    known = {**_trusted(), **settings.waiting}
    DATA.mkdir(parents=True, exist_ok=True)
    temporary = DATA / "trusted.tmp"
    temporary.write_text(json.dumps(known, indent=2), encoding="utf-8")
    os.replace(temporary, DATA / "trusted.json")
    with _lock:
        _state["stamp"] = None


def load() -> Settings:
    """
    Read the three settings files. Problems are collected, never raised.

    A project's files may come from someone else, so what they loosen (allow
    rules, a freer mode, commands to run) only counts once the user trusts them.
    What they tighten counts right away.
    """
    settings = Settings()
    trusted = _trusted()
    for path in settings_files():
        try:
            raw = path.read_bytes()
            data = json.loads(raw.decode("utf-8-sig"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as e:
            settings.problems.append(f"{path}: {e}")
            continue
        permissions = data.get("permissions", {}) if isinstance(data, dict) else None
        if not isinstance(permissions, dict):
            settings.problems.append(f"{path}: \"permissions\" must be an object")
            continue
        digest = hashlib.sha256(raw).hexdigest()
        trusts = path.parent == DATA or trusted.get(str(path)) == digest

        def allowed(what: str) -> bool:
            if not trusts:
                settings.untrusted.append(what)
                settings.waiting[str(path)] = digest
            return trusts

        _servers(data, path, settings, allowed)
        if path.name == ".mcp.json":        # it has nothing else that is meant for Ouro
            continue
        checks = data.get("checks", {})
        if isinstance(checks, bool):
            settings.check_files = checks
        elif not isinstance(checks, dict) or not all(isinstance(c, str) and c.strip() for c in checks.values()):
            settings.problems.append(f"{path}: \"checks\" must be false, or an object such as {{\"*.py\": \"ruff check {{file}}\"}}")
        else:
            settings.checks.update({p: c for p, c in checks.items() if allowed(f"run after changes to {p}: {c}")})
        for hook in _hooks(data.get("hooks", {}), str(path), settings.problems):
            when = f"{hook.event}{f' {hook.rule.text}' if hook.rule else ''}"
            if allowed(f"run at {when}: {hook.run}"):
                settings.hooks.append(hook)
        mode = permissions.get("mode", permissions.get("defaultMode"))
        if mode is not None:
            if mode in MODES:
                if mode in ("default", "plan") or allowed(f"mode: {mode}"):
                    settings.mode = mode
            else:
                settings.problems.append(f"{path}: unknown mode {mode!r}; use one of {', '.join(MODES)}")
        for kind in ("allow", "ask", "deny"):
            for text in permissions.get(kind, []) or []:
                try:
                    rule = parse_rule(text, str(path))
                    if kind != "allow" or allowed(f"allow: {rule.text}"):
                        getattr(settings, kind).append(rule)
                except ValueError as e:
                    settings.problems.append(f"{path}: {e}")
    return settings


# ── The current mode and rules ─────────────────────────────────────

_lock = threading.Lock()
_state = {"mode": "default", "settings": Settings(), "stamp": None}


def _stamp() -> Tuple:
    def one(path):
        try:
            info = path.stat()
            return info.st_mtime_ns, info.st_size
        except OSError:
            return None
    return tuple((str(p), one(p)) for p in settings_files())


def settings() -> Settings:
    """The rules, read again whenever a settings file changed."""
    stamp = _stamp()
    with _lock:
        if stamp != _state["stamp"]:
            _state["settings"], _state["stamp"] = load(), stamp
        return _state["settings"]


def start(mode: Optional[str] = None) -> Settings:
    """At startup: a mode given on the command line, else the one in the settings, else default."""
    current = settings()
    set_mode(mode or current.mode or "default")
    return current


def mode() -> str:
    with _lock:
        return _state["mode"]


def set_mode(new: str) -> None:
    if new not in MODES:
        raise ValueError(f"unknown mode {new!r}; use one of {', '.join(MODES)}")
    with _lock:
        _state["mode"] = new


def next_mode() -> str:
    """Shift+Tab: the next mode in default → accept-edits → plan → default."""
    current = mode()
    new = CYCLE[(CYCLE.index(current) + 1) % len(CYCLE)] if current in CYCLE else "default"
    set_mode(new)
    return new


# ── Matching ───────────────────────────────────────────────────────

def _project_path(value) -> Optional[str]:
    """A path as a rule sees it: relative to the project, with forward slashes."""
    if not isinstance(value, str) or not value:
        value = "."
    full = os.path.realpath(os.path.join(os.getcwd(), value))
    try:
        relative = os.path.relpath(full, os.path.realpath(os.getcwd()))
    except ValueError:          # another drive
        return full.replace("\\", "/")
    return relative.replace("\\", "/")


def _parts(command: str) -> List[str]:
    return [p.strip() for p in re.split(r"&&|\|\||[;|&\n]", command) if p.strip()]


def _covers(kind: str, tool_name: str) -> bool:
    return tool_name.startswith("mcp__") if kind == "mcp" else tool_name in KINDS[kind]


def changes(tool_name: str) -> bool:
    """Whether a tool can change something. Other programs' tools count, unless their server says otherwise."""
    from ouro.utils import mcp

    return tool_name in CHANGE_TOOLS or (mcp.is_mcp(tool_name) and not mcp.read_only(tool_name))


def _matches(rule: Rule, tool_name: str, args: dict, deny: bool) -> bool:
    if not _covers(rule.kind, tool_name):
        return False
    if not rule.pattern:
        return True
    if rule.kind == "bash":
        command = str(args.get("command") or "").strip()
        if not command:
            return False
        if deny:        # a denied command can't hide inside a chain
            return any(fnmatch.fnmatchcase(part, rule.pattern) for part in [command, *_parts(command)])
        if CHAINING.search(command):
            return command == rule.pattern      # a chain is only allowed when written out exactly
        return fnmatch.fnmatchcase(command, rule.pattern)
    if rule.kind in ("edit", "read"):
        key = "file_path" if "file_path" in args else "path" if "path" in args else "pattern"
        path = _project_path(args.get(key))
        pattern = rule.pattern[2:] if rule.pattern.startswith("./") else rule.pattern
        return fnmatch.fnmatch(path, pattern) or (pattern.endswith("/**") and path == pattern[:-3])
    if rule.kind == "mcp":
        name = tool_name[len("mcp__"):]
        pattern = rule.pattern.removeprefix("mcp__")
        return fnmatch.fnmatchcase(name, pattern if "__" in pattern else f"{pattern}__*")
    if rule.kind == "webfetch":
        host = (urlparse(str(args.get("url") or "")).hostname or "").lower()
        site = rule.pattern.lower().removeprefix("domain:")
        return host == site or host.endswith("." + site)
    return True


def matches(rule: Rule, tool_name: str, args: dict) -> bool:
    """Whether a hook's rule covers a tool call, also as one part of a longer command."""
    return _matches(rule, tool_name, args, deny=True)


def _first(rules: List[Rule], tool_name: str, args: dict, deny: bool = False) -> Optional[Rule]:
    return next((r for r in rules if _matches(r, tool_name, args, deny)), None)


def decide(tool_name: str, args: dict) -> Decision:
    """Whether a tool call goes through, needs the user, or is refused."""
    current, rules = mode(), settings()
    denied = _first(rules.deny, tool_name, args, deny=True)
    if denied:
        return Decision("deny", f"Refused by the rule \"deny: {denied.text}\" in {denied.source}, so nothing was done. "
                                "Find another way, or tell the user what you need.")
    if current == "plan" and changes(tool_name):
        return Decision("deny", PLAN_REFUSAL)
    if _first(rules.ask, tool_name, args):
        return Decision("ask")
    if tool_name not in CHANGE_TOOLS and not _covers("mcp", tool_name):
        return Decision("allow")
    if current == "bypass" or (current == "accept-edits" and tool_name in FILE_TOOLS):
        return Decision("allow")
    if tool_name != "prove_fix" or args.get("stage") == "before":
        if _first(rules.allow, tool_name, args):
            return Decision("allow")
    return Decision("ask")
