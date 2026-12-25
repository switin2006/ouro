"""
Terminal commands that show or change something about the session:
/init /model /resume /context /cost /doctor /export /commands /skills /agents /hooks /mcp

Each takes (agent, rest of the line, console). A command that wants Ouro to do
some work returns the request to send; the others return "".
"""
import importlib.util
import os
import platform
import sys
import time
from pathlib import Path
from typing import List, NamedTuple

from rich.markup import escape

from ouro import __version__, permissions, session
from ouro.utils import extend, file_state, mcp, notes, plans, repo_map, secure_fs, todos
from ouro.utils.config import Config
from ouro.utils.llm import extra_body, make_client
from ouro.utils.paths import DATA, ENV_FILE
from ouro.utils.prompts import NOTES_FILE, project_notes
from ouro.utils.stop import wait_for

CHECK_SECONDS = 25
MAX_LISTED = 25
WAIT_FOR_SERVERS = 30       # seconds

INIT_PROMPT = """Write an AGENTS.md file for this project: the notes a coding agent reads before every request.

1. Explore first: the README, the project and tool configuration, CI files, the main code and a few tests.
2. If there is an AGENTS.md already, read it and improve it: keep what is right, fix what is outdated, and add what is missing.
3. Write down only what you found in the files, and what an agent can't see at a glance:
   - what the project does, in one or two sentences
   - the exact commands to install, run, test (all tests, and a single one) and lint
   - how the code is organized: the few folders and files that matter, and how they work together
   - conventions the code really follows, and anything surprising that is easy to get wrong
4. Keep it under 60 lines. No general advice such as "write clean code", no list of every file, no secrets, nothing made up. If something is unclear, leave it out.

In your answer, say what you weren't sure about.{extra}"""


def _tokens(text: str) -> int:
    return len(text) // 4


# ── /init ──────────────────────────────────────────────────────────

def init(agent, rest: str, console) -> str:
    if permissions.mode() == "plan":
        console.print("[yellow]Plan mode is on, so AGENTS.md can't be written. Switch with Shift+Tab first.[/yellow]")
        return ""
    return INIT_PROMPT.replace("{extra}", f"\n\nThe user adds: {rest}" if rest else "")


# ── /model ─────────────────────────────────────────────────────────

def _try_model(client, model: str) -> str:
    """"" if the model answers, else what went wrong."""
    if hasattr(client, "with_options"):
        client = client.with_options(timeout=CHECK_SECONDS, max_retries=0)
    options = {"extra_body": extra_body()} if extra_body() else {}
    try:
        wait_for(lambda: client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": "Say ok."}], max_tokens=5, **options))
    except Exception as e:
        text = " ".join(str(e).split())
        if "401" in text or "403" in text:
            return "the provider refused the API key"
        if "429" in text:
            return "the provider says there were too many requests; try again in a minute"
        if "404" in text or "not found" in text.lower() or "does not exist" in text:
            return "the provider doesn't have this model, or your key can't use it"
        return text[:200] or type(e).__name__
    return ""


def model(agent, rest: str, console) -> str:
    """/model shows the current one, /model <part of a name> lists matches, /model <full name> switches."""
    if not rest:
        console.print(f"[bold]Model:[/bold] {escape(Config.MODEL_ID)}  [dim]at {escape(Config.OPENAI_BASE_URL)}[/dim]", highlight=False)
        console.print("[dim]/model qwen lists the models with that in their name; /model <full name> switches.[/dim]")
        return ""
    try:
        with console.status("Asking the provider for its models..."):
            names = sorted(wait_for(lambda: [m.id for m in agent.client.models.list()]))
    except Exception:
        names = []          # not every provider has a list; a full name can still be tried
    if rest not in names:
        found = [n for n in names if rest.lower() in n.lower()]
        if found:
            for name in found[:MAX_LISTED]:
                console.print(f"  {escape(name)}", highlight=False)
            if len(found) > MAX_LISTED:
                console.print(f"  [dim]... and {len(found) - MAX_LISTED} more[/dim]")
            console.print("[dim]Type /model and a full name to switch. Ouro needs a chat model that can use tools.[/dim]")
            return ""
        if names:
            console.print(f"[red]The provider has no model with {escape(repr(rest))} in its name.[/red]")
            return ""
    with console.status(f"Trying {escape(rest)}..."):
        problem = _try_model(agent.client, rest)
    if problem:
        console.print(f"[red]Not switched: {escape(problem)}.[/red] [dim]Still using {escape(Config.MODEL_ID)}.[/dim]", highlight=False)
        return ""
    Config.MODEL_ID = rest
    agent.runlog.event("model_changed", model=rest)
    setting = "NVIDIA_MODEL" if Config.IS_NVIDIA else "OPENROUTER_MODEL" if Config.IS_OPENROUTER else "MODEL_ID"
    console.print(f"[green]✓ Now using {escape(rest)}[/green] [dim]until you close Ouro. "
                  f"To keep it, put {setting}={escape(rest)} in {escape(str(ENV_FILE))}[/dim]", highlight=False)
    return ""


# ── /resume ────────────────────────────────────────────────────────

def _ago(when: float) -> str:
    minutes = int(max(0, time.time() - when) // 60)
    for size, unit in ((1440, "day"), (60, "hour"), (1, "minute")):
        if minutes >= size:
            n = minutes // size
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    return "just now"


def resume(agent, rest: str, console) -> str:
    """Pick one of this project's earlier conversations. Returns "resumed" through agent state, not a request."""
    found = [c for c in session.conversations() if not session.is_current(c.path)][:15]
    if not found:
        console.print("[dim]There are no other conversations in this folder.[/dim]")
        return ""
    if not rest:
        console.print("[bold]Earlier conversations here[/bold]")
        for n, c in enumerate(found, 1):
            title = " ".join(c.title.split())
            console.print(f"  [bold]{n:2}[/bold]  {escape(title[:80])}  [dim]{_ago(c.when)}, {c.requests} "
                          f"request{'s' if c.requests != 1 else ''}[/dim]", highlight=False)
        try:
            rest = console.input("  Number (Enter cancels) ❯ ").strip()
        except EOFError:
            rest = ""
    if not rest.isdigit() or not 1 <= int(rest) <= len(found):
        console.print("[dim]Nothing changed.[/dim]")
        return ""
    chosen = found[int(rest) - 1]
    messages = session.load_conversation(chosen.path)
    if not messages:
        console.print("[red]That conversation can't be read.[/red]")
        return ""
    agent.memory.restore(messages)
    agent.memory.set_summary(*session.load_summary(chosen.path))
    agent.memory.finish_stopped_request()
    session.use(chosen.path)
    file_state.forget()         # files may have changed since, so they have to be read again
    todos.clear()
    plans.clear()
    console.print(f"[green]✓ Back in:[/green] {escape(' '.join(chosen.title.split())[:80])}", highlight=False)
    return ""


# ── /context and /cost ─────────────────────────────────────────────

def context(agent, rest: str, console) -> str:
    import json

    memory = agent.memory
    visible = memory._visible()
    system = memory.system_prompt["content"]
    extras = {"Skills and subagents": extend.for_prompt(), "Connected servers": mcp.for_prompt(),
              "Project map": repo_map.for_prompt(), "Remembered notes": notes.for_prompt(), NOTES_FILE: project_notes()}
    extras = {name: _tokens(text) for name, text in extras.items() if text and text in system}
    size = memory._estimate_tokens
    rows = [
        ("Instructions", _tokens(system) - sum(extras.values())), *extras.items(),
        ("Tool descriptions", _tokens(json.dumps(agent.tools))),
        ("Summary of earlier parts", sum(map(size, memory._summary_messages()))),
        ("Your messages", sum(size(m) for m in visible if m["role"] in ("user", "system"))),
        ("Ouro's messages and tool calls", sum(size(m) for m in visible if m["role"] == "assistant")),
        ("Tool results", sum(size(m) for m in visible if m["role"] == "tool")),
    ]
    limit = memory.safe_token_limit
    for name, tokens in rows:
        if tokens:
            bar = "█" * min(30, round(30 * tokens / limit))
            console.print(f"  {name:32} {tokens:>7,}  [#f97316]{bar}[/#f97316]", highlight=False)
    console.print(f"[bold]About {sum(t for _, t in rows):,} of {limit:,} tokens.[/bold] [dim]At 80%, the older part is "
                  "summarized. /compact does it now, /clear starts over.[/dim]", highlight=False)
    return ""


def cost(agent, rest: str, console) -> str:
    total = agent.session_usage
    console.print(f"[bold]This session:[/bold] {total.model_calls} model calls, {total.tool_calls} tool calls, "
                  f"{total.prompt_tokens:,} tokens in, {total.completion_tokens:,} out, {total.seconds:.0f}s of work", highlight=False)
    if total.cost is not None:
        console.print(f"[bold]Cost:[/bold] ${total.cost:.4f}", highlight=False)
    elif Config.IS_NVIDIA:
        console.print("[dim]Free: NVIDIA's API doesn't charge for this.[/dim]")
    else:
        console.print("[dim]The provider doesn't report costs.[/dim]")
    console.print("[dim]Subagents and reviews count separately; ouro-logs shows them.[/dim]")
    return ""


# ── /doctor ────────────────────────────────────────────────────────

class Finding(NamedTuple):
    level: str          # "ok", "note" or "problem"
    text: str
    fix: str = ""


def examine(client=None) -> List[Finding]:
    """Look at everything Ouro needs. Never includes a key or its parts."""
    found = [Finding("ok", f"Ouro {__version__}, Python {platform.python_version()} on {platform.system()}")]
    provider = "NVIDIA" if Config.IS_NVIDIA else "OpenRouter" if Config.IS_OPENROUTER else Config.OPENAI_BASE_URL
    if not Config.OPENAI_API_KEY:
        found.append(Finding("problem", "There is no API key.",
                             f"Get a free one at https://build.nvidia.com and put NVIDIA_API_KEY=... in {ENV_FILE}"))
    else:
        started = time.time()
        problem = _try_model(client or make_client(), Config.MODEL_ID)
        if problem:
            found.append(Finding("problem", f"{provider}, {Config.MODEL_ID}: {problem}",
                                 f"Check the key and the model in {ENV_FILE}, or pick another model with /model"))
        else:
            found.append(Finding("ok", f"{provider} answers with {Config.MODEL_ID} ({time.time() - started:.1f}s)"))
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        test = DATA / f".write-test-{os.getpid()}"
        test.write_text("x", encoding="utf-8")
        test.unlink()
        found.append(Finding("ok", f"Settings, notes and logs are in {DATA}"))
    except OSError as e:
        found.append(Finding("problem", f"Ouro can't write to {DATA}: {e}", "Set OURO_HOME to a folder it can write to"))
    if secure_fs.find_program("git"):
        found.append(Finding("ok", "git is installed"))
    else:
        found.append(Finding("note", "git wasn't found; /review then only sees Ouro's own changes", "Install git"))
    if importlib.util.find_spec("pyflakes") is None:
        found.append(Finding("note", "pyflakes is missing, so undefined names in Python aren't noticed", "pip install pyflakes"))
    others = [name for name in ("node", "gofmt", "php") if secure_fs.find_program(name)]
    found.append(Finding("ok", "Syntax checks after edits: Python, JSON, TOML" + "".join(f", {n}" for n in others)))
    current = permissions.settings()
    found += [Finding("problem", f"Settings: {text}", "Correct the file") for text in current.problems]
    mcp.sync(current.servers)
    mcp.wait(WAIT_FOR_SERVERS)
    for server in mcp.servers():
        if server.state == "ready":
            found.append(Finding("ok", f"MCP server {server.name}: {len(server.tools)} tools"))
        else:
            found.append(Finding("problem", f"MCP server {server.name}: {server.problem or 'still connecting'}",
                                 "Correct it in the settings file, then /mcp restart " + server.name))
    for kind in extend.KINDS:
        found += [Finding("problem", text, "Correct the file") for text in extend.find(kind)[1]]
    if current.untrusted:
        found.append(Finding("note", "Some settings of this project aren't used, because you haven't agreed to them",
                             "Start ouro here and answer the question"))
    if project_notes():
        found.append(Finding("ok", f"{NOTES_FILE} is in use"))
    else:
        found.append(Finding("note", f"This project has no {NOTES_FILE}", "/init writes one"))
    if Path.home().resolve() == secure_fs.PROJECT_ROOT:
        found.append(Finding("note", "You started Ouro in your home folder", "Start it in a project folder instead"))
    if sys.version_info < (3, 11):
        found.append(Finding("note", "TOML files aren't checked with Python 3.10", "Use Python 3.11 or newer"))
    return found


def doctor(agent, rest: str, console) -> str:
    with console.status("Checking..."):
        found = examine(agent.client if agent else None)
    marks = {"ok": "[green]✓[/green]", "note": "[yellow]![/yellow]", "problem": "[bold red]✗[/bold red]"}
    for finding in found:
        console.print(f"  {marks[finding.level]} {escape(finding.text)}", highlight=False)
        if finding.fix:
            console.print(f"      [dim]→ {escape(finding.fix)}[/dim]", highlight=False)
    bad = sum(f.level == "problem" for f in found)
    console.print(f"[bold red]{bad} problem{'s' if bad != 1 else ''} to fix.[/bold red]" if bad
                  else "[bold green]Ouro is ready.[/bold green]")
    return "problems" if bad and agent is None else ""


# ── /export ────────────────────────────────────────────────────────

def as_markdown(messages: List[dict]) -> str:
    """A conversation as a readable page: what was said, and one line for each tool call."""
    lines = [f"# Conversation with Ouro, {time.strftime('%Y-%m-%d %H:%M')}", ""]
    for message in messages:
        text = str(message.get("content") or "").strip()
        if message["role"] == "user" and text:
            text, _, attached = text.partition("\n\n[Attached by the user with @]")
            lines += ["## You", "", text, *(["", "*(files attached)*"] if attached else []), ""]
        elif message["role"] == "assistant":
            calls = message.get("tool_calls") or []
            if text or calls:
                lines += ["## Ouro", ""]
            if text:
                lines += [text, ""]
            for call in calls:
                function = call.get("function", {})
                shown = " ".join(str(function.get("arguments", "")).split()).replace("`", "'")
                lines.append(f"- `{function.get('name')}` `{shown[:150]}{'...' if len(shown) > 150 else ''}`")
            if calls:
                lines.append("")
    return "\n".join(lines)


def export(agent, rest: str, console) -> str:
    messages = agent.memory.messages[1:]
    if not messages:
        console.print("[dim]There is no conversation to export yet.[/dim]")
        return ""
    name = rest or f"ouro-conversation-{time.strftime('%Y%m%d-%H%M%S')}.md"
    try:
        path = secure_fs.resolve_path(name)
        with open(path, "x", encoding="utf-8", newline="\n") as f:      # "x": never replaces a file
            f.write(as_markdown(messages))
    except FileExistsError:
        console.print(f"[red]{escape(name)} already exists. Choose another name.[/red]")
        return ""
    except (OSError, secure_fs.SecurityError) as e:
        console.print(f"[red]Not saved: {escape(str(e))}[/red]")
        return ""
    console.print(f"[green]✓ Saved {escape(name)}[/green] [dim]Read it before you share it: it has everything you both wrote.[/dim]",
                  highlight=False)
    return ""


# ── /commands /skills /agents /hooks ───────────────────────────────

EXAMPLES = {"commands": "fix-issue.md", "skills": "release/SKILL.md", "agents": "reviewer.md"}


def _show(kind: str, console) -> str:
    found, problems = extend.find(kind)
    for extra in found.values():
        where = "yours" if extra.personal else "project"
        name = f"/{extra.name}" if kind == "commands" else extra.name
        note = ", not used: Ouro has a command with this name" if kind == "commands" and extra.name in built_in() else ""
        console.print(f"  [bold]{name}[/bold]  {escape(extra.description)}  [dim]({where}{note})[/dim]", highlight=False)
    for problem in problems:
        console.print(f"  [yellow]⚠ {escape(problem)}[/yellow]", highlight=False)
    if not found:
        console.print(f"[dim]No {kind} yet.[/dim]")
    console.print(f"[dim]Add one as .ouro/{kind}/{EXAMPLES[kind]}, or in {escape(str(DATA / kind))} for every project.[/dim]",
                  highlight=False)
    return ""


def built_in() -> set:
    from ouro.cli import COMMANDS
    return {command[1:] for command in COMMANDS}


def show_hooks(agent, rest: str, console) -> str:
    current = permissions.settings()
    for hook in current.hooks:
        console.print(f"  [bold]{hook.event}[/bold]{f' {escape(hook.rule.text)}' if hook.rule else ''}: "
                      f"{escape(hook.run)}  [dim]{escape(hook.source)}[/dim]", highlight=False)
    if not current.hooks:
        console.print("[dim]No hooks yet.[/dim]")
    if current.untrusted:
        console.print("[yellow]Some of this project's settings aren't used, because you haven't agreed to them.[/yellow]")
    console.print('[dim]Add them under "hooks" in .ouro/settings.json; docs/extending.md explains how.[/dim]')
    return ""


def show_servers(agent, rest: str, console) -> str:
    """/mcp lists the servers, /mcp <name> the tools of one, /mcp restart <name> connects again."""
    words = rest.split()
    if words[:1] == ["restart"] and len(words) == 2:
        if mcp.restart(words[1]):
            console.print(f"[dim]Connecting to {escape(words[1])} again. /mcp shows how it goes.[/dim]")
        else:
            console.print(f"[red]There is no server {escape(words[1])}.[/red]")
        return ""
    found = {s.name: s for s in mcp.servers()}
    if words:
        server = found.get(words[0])
        if server is None:
            console.print(f"[red]There is no server {escape(words[0])}.[/red]")
            return ""
        for tool in server.tools.values():
            text = " ".join(tool.description.split())
            console.print(f"  [bold]{escape(tool.name)}[/bold]  {escape(text[:110])}"
                          f"{'  [dim](only reads)[/dim]' if tool.read_only else ''}", highlight=False)
        for text in server.skipped:
            console.print(f"  [yellow]Left out {escape(text)}[/yellow]", highlight=False)
    for server in [] if words else found.values():
        if server.state == "ready":
            console.print(f"  [green]✓[/green] [bold]{server.name}[/bold]  {len(server.tools)} tools, about "
                          f"{mcp.tokens(server.tools):,} tokens  [dim](MCP {server.version})[/dim]", highlight=False)
            if server.problem:
                console.print(f"      [yellow]{escape(server.problem)}[/yellow]", highlight=False)
        elif server.state == "connecting":
            console.print(f"  [yellow]…[/yellow] [bold]{server.name}[/bold]  connecting", highlight=False)
        else:
            console.print(f"  [red]✗[/red] [bold]{server.name}[/bold]  {escape(server.problem)}", highlight=False)
    if words:
        return ""
    if not found:
        console.print("[dim]No servers yet.[/dim]")
    elif mcp.searching():
        console.print("[dim]That's too much to send with every message, so Ouro searches for the tools it needs.[/dim]")
    if permissions.settings().untrusted:
        console.print("[yellow]Some of this project's settings aren't used, because you haven't agreed to them.[/yellow]")
    console.print('[dim]Add them under "mcpServers" in a settings file; docs/mcp.md explains how. '
                  '/mcp <name> lists the tools of one, /mcp restart <name> connects again.[/dim]')
    return ""


HANDLERS = {"/init": init, "/model": model, "/resume": resume, "/context": context, "/cost": cost,
            "/doctor": doctor, "/export": export,
            "/commands": lambda agent, rest, console: _show("commands", console),
            "/skills": lambda agent, rest, console: _show("skills", console),
            "/agents": lambda agent, rest, console: _show("agents", console),
            "/hooks": show_hooks, "/mcp": show_servers}
HELP = {
    "/init": "Explore the project and write its AGENTS.md: how to run, test and change it",
    "/model [name]": "Show the model, find others, or switch to one",
    "/resume": "Go back to an earlier conversation in this folder",
    "/context": "Show what fills the model's memory",
    "/cost": "Show the totals of this session",
    "/doctor": "Check the key, the model and the settings, and say how to fix what's wrong",
    "/export [file.md]": "Save the conversation as a file",
    "/commands": "Show your own commands, from .ouro/commands",
    "/skills": "Show the skills Ouro can use, from .ouro/skills",
    "/agents": "Show your own subagents, from .ouro/agents",
    "/hooks": "Show the commands that run by themselves",
    "/mcp [name]": "Show the connected MCP servers, or the tools of one; '/mcp restart <name>' connects again",
}
