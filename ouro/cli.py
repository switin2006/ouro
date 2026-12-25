"""
Ouro CLI entry point.

Supports running against any project directory, not just Ouro itself:

    ouro                            # operate on current directory
    ouro --workdir D:/my-project    # operate on a different project
    ouro -C ../other-repo           # short form

The --workdir flag MUST be parsed before importing the agent stack, because
utils/secure_fs.py snapshots PROJECT_ROOT from os.getcwd() at import time.
"""
import os
import sys
import json
import asyncio
import argparse
import re
import shlex
import signal
import subprocess
from contextlib import contextmanager
from datetime import datetime


# ─────────────────────────────────────────────
#  EARLY: parse --workdir and chdir BEFORE
#  any project module is imported.
# ─────────────────────────────────────────────

def _early_parse_workdir() -> tuple:
    """
    Pull --workdir / -C out of sys.argv before argparse does its real run.
    Returns (target_dir, remaining_argv) and DOES NOT consume any other flags.
    """
    target = None
    cleaned = [sys.argv[0]]
    i = 1
    while i < len(sys.argv):
        a = sys.argv[i]
        if a in ("--workdir", "-C"):
            if i + 1 >= len(sys.argv):
                print(f"Error: {a} requires a path argument.", file=sys.stderr)
                sys.exit(2)
            target = sys.argv[i + 1]
            i += 2
        elif a.startswith("--workdir="):
            target = a.split("=", 1)[1]
            i += 1
        else:
            cleaned.append(a)
            i += 1
    sys.argv = cleaned
    return target


_workdir = _early_parse_workdir()

if _workdir:
    target_abs = os.path.abspath(os.path.expanduser(_workdir))
    if not os.path.isdir(target_abs):
        print(f"Error: workdir does not exist or is not a directory: {target_abs}",
              file=sys.stderr)
        sys.exit(2)
    os.chdir(target_abs)
    print(f"[Ouro] Working in: {target_abs}", file=sys.stderr)

# Ouro's own .env comes first, so the API key is found from any folder. Then the
# project's .env, if any, overrides it.
try:
    from dotenv import load_dotenv

    from ouro.utils.paths import ENV_FILE

    load_dotenv(ENV_FILE, override=False)
    _project_env = os.path.join(os.getcwd(), ".env")
    if os.path.exists(_project_env) and os.path.abspath(_project_env) != os.path.abspath(ENV_FILE):
        load_dotenv(_project_env, override=True)
except Exception:
    pass

# ─────────────────────────────────────────────
#  Now safe to import the rest
# ─────────────────────────────────────────────

from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion, ThreadedCompleter
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.styles import Style
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory

from rich.console import Console
from rich.markdown import Markdown
from rich.padding import Padding
from rich.syntax import Syntax
from rich.panel import Panel
from rich.live import Live
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text
from rich.rule import Rule
from rich import box
from rich.markup import escape

from ouro import __version__, commands, permissions, review
from ouro.agents import WorkerAgent
from ouro.main import Agent, AgentEvent, Config
from ouro.session import (
    Approvals, UndoHistory, forget_conversation, last_file, load_conversation, load_summary, new_conversation,
    save_conversation, use,
)
from ouro.tool_registry import (
    format_for_model, get_all_tool_schemas, set_approver, set_change_listener, set_plan_handler, set_question_handler,
)
from ouro.utils import attach, extend, mcp, notes, plans, proof, repo_map, todos
from ouro.utils.prompts import NOTES_FILE, project_notes
from ouro.utils.secure_fs import SecurityError, find_program, resolve_path
from ouro.utils.stop import stops

# ─────────────────────────────────────────────
#  Console & Style
# ─────────────────────────────────────────────
console = Console()

prompt_style = Style.from_dict({
    "prompt": "#00d7ff bold",
    "mode": "#f97316 bold",
    "bottom-toolbar": "noreverse #9ca3af",
})

# ─────────────────────────────────────────────
#  Visual Helpers
# ─────────────────────────────────────────────

BANNER = r"""
    ___    _   _   ____     ___
   / _ \  | | | | |  _ \   / _ \
  | | | | | | | | | |_) | | | | |
  | |_| | | |_| | |  _ <  | |_| |
   \___/   \___/  |_| \_\  \___/
"""

TOOL_ICONS = {
    "bash_tool":        "⚡",
    "read_file":        "📖",
    "write_file":       "✍️ ",
    "edit_file":        "🔧",
    "list_files":       "📂",
    "glob_tool":        "🔍",
    "repo_map":         "🗺️ ",
    "remember":         "🧠",
    "grep_tool":        "🔎",
    "web_search":       "🌐",
    "fetch_url":        "🌍",
    "question_tool":    "❓",
    "todo_write":       "📝",
    "exit_plan_mode":   "📋",
    "use_skill":        "📘",
    "find_tools":       "🔎",
    "code_exec":        "🐍",
    "spawn_agent":      "🤖",
    "prove_fix":        "🧪",
}

COLOR = "#f97316"           # Ouro's orange
SUBAGENT_COLORS = {"explore": "#22d3ee", "general": "#a78bfa"}


def print_banner(tool_count: int = 0):
    color = COLOR
    console.print(f"[bold {color}]{BANNER}[/bold {color}]")
    notes = f"   [bold white]Notes:[/bold white] [dim]{NOTES_FILE}[/dim]" if project_notes() else ""
    console.print(
        Panel.fit(
            f"[bold white]Model:[/bold white] [dim]{Config.MODEL_ID}[/dim]   "
            f"[bold white]Tools:[/bold white] [dim]{tool_count or '?'} loaded[/dim]\n"
            f"[bold white]Mode:[/bold white] [dim]{permissions.mode()}[/dim]   "
            f"[bold white]Workdir:[/bold white] [dim]{escape(os.getcwd())}[/dim]{notes}\n"
            f"[dim]Type [bold white]/help[/bold white] for commands  •  "
            f"[bold white]/tools[/bold white] to list tools  •  "
            f"[bold white]exit[/bold white] to quit[/dim]",
            border_style=color,
            title=f"[bold {color}]◯ Ouro ◯[/bold {color}]",
        )
    )


def _one_line(value, limit: int = 40) -> str:
    """A short preview of an argument that never breaks the line."""
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def print_tool_call(tool_name: str, args: dict):
    icon = TOOL_ICONS.get(tool_name, "🔩")
    if tool_name == "prove_fix" and args.get("stage") == "after":
        args = {"stage": "after"}       # it always repeats the first command
    if tool_name == "todo_write":
        args = {}                       # the list itself is shown next
    args_preview = ", ".join(
        f"[dim]{k}[/dim]=[cyan]{escape(_one_line(v))}[/cyan]"
        for k, v in args.items()
        if v is not None
    )
    console.print(
        f"  {icon} [bold yellow]{tool_name}[/bold yellow]  {args_preview}",
        highlight=False,
    )


def print_tool_result_summary(tool_name: str, raw_result: str):
    """Shows a one-line status badge after a tool completes."""
    try:
        res = json.loads(raw_result)
        status = res.get("status", "")
        error  = res.get("error")
        if error:
            badge = f"[bold red]✗ failed[/bold red]  [dim]{escape(_one_line(error, 60))}[/dim]"
        elif res.get("exit_code", 0) != 0:
            badge = f"[bold red]✗ exit code {res['exit_code']}[/bold red]"
        elif "exit_code" in res:
            badge = "[bold green]✓ exit code 0[/bold green]"
        elif status == "held":
            badge = "[yellow]⏸ not yet: show a failing test first[/yellow]"
        elif status == "success":
            badge = "[bold green]✓ done[/bold green]"
        else:
            badge = "[dim]↩ returned[/dim]"
    except Exception:
        badge = "[dim]↩ returned[/dim]"

    console.print(f"    └─ {badge}", highlight=False)


def format_diff(diff_text: str) -> Syntax:
    return Syntax(diff_text, "diff", theme="monokai", line_numbers=True)


def print_help():
    table = Table(
        title="[bold cyan]Available Commands[/bold cyan]",
        box=box.ROUNDED,
        border_style="cyan",
        show_header=True,
        header_style="bold white",
    )
    table.add_column("Command", style="bold yellow", no_wrap=True)
    table.add_column("Description")
    table.add_row("/help",              "Show this help message")
    table.add_row("/tools",             "List all loaded tools with descriptions")
    table.add_row("/undo",              "Take back the file changes of the last request")
    table.add_row("/rewind",            "Go back to an earlier message: code, conversation or both")
    table.add_row("/mode [name]",       "Show or switch the permission mode: " + ", ".join(permissions.MODES))
    table.add_row("Shift+Tab",          "Switch between default, accept-edits and plan mode")
    table.add_row("/plan <task>",       "Plan a task first, without changing anything")
    table.add_row("/plan",              "Show the latest plan; also /plan list, /plan edit and /plan run")
    table.add_row("/permissions",       "Show the mode, your rules and the settings files")
    table.add_row("/approvals",         "Show what you always allow; '/approvals clear' resets it")
    table.add_row("@file",              "Send a file with your message: @app.py, @app.py:10-40 or @folder/")
    table.add_row("/remember <fact>",   "Save a note about this project; '/remember personal <fact>' for every project")
    table.add_row("/memory",            "Show the saved notes; '/memory forget 2' or 'forget personal 2' removes one")
    table.add_row("/compact",           "Summarize the conversation so far to make room")
    table.add_row("/review [focus]",    "A second agent looks for mistakes in the changes")
    table.add_row("/proof [file.md]",   "Save a report of the last proof, to share or add to a pull request")
    table.add_row("/security-review",   "The same, but only for security problems")
    for command, text in commands.HELP.items():
        table.add_row(escape(command), text)
    table.add_row("/clear",             "Clear conversation history")
    table.add_row("/cwd",               "Show current working directory")
    table.add_row("Ctrl+C",             "Stop what Ouro is doing and keep the conversation")
    table.add_row("exit / quit",        "Exit Ouro; 'ouro --continue' picks the conversation up again")
    console.print(table)


def print_tools_table(schemas: list):
    table = Table(
        title="[bold cyan]Loaded Tools[/bold cyan]",
        box=box.ROUNDED,
        border_style="cyan",
        show_header=True,
        header_style="bold white",
    )
    table.add_column("#",    style="dim", width=3)
    table.add_column("Icon", width=4)
    table.add_column("Name",        style="bold yellow", no_wrap=True)
    table.add_column("Description", style="white")

    for i, schema in enumerate(schemas, 1):
        fn = schema.get("function", {})
        name = fn.get("name", "?")
        desc = fn.get("description", "").split("\n")[0][:65]
        icon = TOOL_ICONS.get(name, "🔩")
        table.add_row(str(i), icon, name, desc)

    console.print(table)

# ─────────────────────────────────────────────
#  Tool Approval
# ─────────────────────────────────────────────

def _printable(value) -> str:
    """Show control characters as escapes so a call can't hide part of itself."""
    return "".join(
        c if c.isprintable() or c in "\n\t" else repr(c)[1:-1]
        for c in str(value)
    )


approvals = Approvals()
undo_history = UndoHistory()


def approve_tool_call(tool_name: str, args: dict) -> bool:
    """Show the full call and ask. Anything but y/yes or a/always is a rejection."""
    console.print(Rule(f"[bold yellow]⚠ Approve {tool_name}?[/bold yellow]", style="yellow"))
    for key, value in args.items():
        console.print(f"{key}: {_printable(value)}", markup=False, highlight=False, emoji=False)
    try:
        if tool_name == "prove_fix":
            console.print("[dim]The same command runs again after the change, without asking, and up to 11 times in a temporary copy.[/dim]")
        covers = approvals.always_means(tool_name)
        choices = f"y/N, a = always allow {covers}" if covers else "y/N"
        ans = console.input(f"  [bold yellow]Allow? ({choices}) ❯ [/bold yellow]")
    except EOFError:        # Ctrl+C isn't a "no": it stops the whole request
        ans = ""
    ans = ans.strip().lower()
    always = covers and ans in ("a", "always")
    if always:
        approvals.remember(tool_name, args)
    approved = always or ans in ("y", "yes")
    if not approved:
        console.print("  [red]✗ Action rejected.[/red]")
    return bool(approved)


def print_undo():
    """Take back Ouro's last file changes and say what happened."""
    result = undo_history.undo()
    if result is None:
        console.print("[dim]Nothing to undo.[/dim]")
        return
    for name in result["restored"]:
        console.print(f"[green]✓ Restored {escape(name)}[/green]")
    for name in result["deleted"]:
        console.print(f"[green]✓ Removed {escape(name)}, which Ouro had created[/green]")
    for name in result["kept"]:
        console.print(f"[yellow]Left {escape(name)} alone: it was changed again since[/yellow]")


def print_approvals():
    allowed = approvals.describe()
    if not allowed:
        console.print("[dim]Nothing is always allowed. Answer 'a' when Ouro asks to allow something for this session.[/dim]")
        return
    console.print("[bold]Always allowed until you close Ouro:[/bold]")
    for item in allowed:
        console.print(f"  • {escape(_printable(item))}", highlight=False)
    console.print("[dim]/approvals clear asks about everything again.[/dim]")


# ─────────────────────────────────────────────
#  Question Tool Callback
# ─────────────────────────────────────────────

def ask_questions(questions: list) -> list:
    """Ask the user the agent's questions (question_tool). Empty answers are allowed."""
    console.print(Rule("[bold yellow]⟳ Ouro needs your input[/bold yellow]", style="yellow"))
    answers = []
    for q in questions:
        console.print(f"  [bold cyan]?[/bold cyan] {escape(_printable(q))}", highlight=False)
        try:
            ans = console.input("  [bold cyan]❯ [/bold cyan]")
        except EOFError:
            ans = ""
        answers.append(ans.strip())
    console.print(Rule(style="yellow"))
    return answers


def format_stats(stats: dict) -> str:
    """One dim line of totals for a request: steps, tools, tokens, cost, time."""
    def k(n):
        return f"{n / 1000:.1f}k" if n >= 1000 else str(n)
    parts = [
        f"{stats.get('model_calls', 0)} model calls",
        f"{stats.get('tool_calls', 0)} tool calls",
        f"{k(stats.get('prompt_tokens', 0))} in / {k(stats.get('completion_tokens', 0))} out tokens",
    ]
    if stats.get("cost") is not None:
        parts.append(f"${stats['cost']:.4f}")
    parts.append(f"{stats.get('seconds', 0):.0f}s")
    return "  ·  ".join(parts)

# ─────────────────────────────────────────────
#  One request
# ─────────────────────────────────────────────

class LiveReply:
    """The reply so far. Shows its last lines when it is longer than the window."""

    def __init__(self, text: str, color: str):
        self.text = text
        self.color = color

    def __rich_console__(self, console, options):
        inner = options.update(width=max(20, options.max_width - 6), height=None)
        lines = console.render_lines(Markdown(self.text), inner, pad=False)
        room = max(3, console.size.height - 7)
        shown = Text("\n").join(
            Text.assemble(*((s.text, s.style or "") for s in line if not s.control)) for line in lines[-room:]
        )
        yield Panel(shown, title=f"[{self.color}]✦ Ouro[/{self.color}]", border_style="dim", padding=(1, 2))


@contextmanager
def ctrl_c_interrupts():
    """
    Make Ctrl+C raise KeyboardInterrupt here. asyncio would otherwise only
    cancel the main loop, which does nothing until the request is over.
    """
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, before)


def print_answer(text: str, color: str) -> None:
    console.print(Panel(Markdown(text), title=f"[bold {color}]✦ Ouro[/bold {color}]",
                        border_style=color, padding=(1, 2)))


def print_error(text: str) -> None:
    console.print(Panel(Text(str(text), style="bold red"), title="[bold red]⚠ Error[/bold red]", border_style="red"))


def print_worker_result(raw: str) -> None:
    try:
        result = json.loads(raw)
    except ValueError:
        return
    if result.get("status") != "success":
        return
    kind, answer = result.get("agent_type", "?"), result.get("answer", "")
    color = SUBAGENT_COLORS.get(kind, COLOR)
    console.print(Panel(
        Text(answer[:400] + "..." if len(answer) > 400 else answer),
        title=f"[bold {color}]🤖 {kind} agent  {result.get('tool_calls_made', 0)} tool calls[/bold {color}]",
        border_style=color, padding=(0, 1),
    ))


def edit_file(path) -> bool:
    """Open a file in the user's editor and wait until it is closed."""
    chosen = os.getenv("VISUAL") or os.getenv("EDITOR")
    if chosen:
        # On Windows, a path in quotes has to stay one word and lose its quotes.
        command = [word.strip('"') for word in shlex.split(chosen, posix=os.name != "nt")]
    else:
        names = ("notepad",) if os.name == "nt" else ("nano", "vim", "vi")
        command = [found for name in names if (found := find_program(name))][:1]
    if not command:
        console.print("  [yellow]No editor found. Set the EDITOR variable to one.[/yellow]")
        return False
    console.print("  [dim]Save the file and close the editor to go on.[/dim]")
    try:
        subprocess.run([*command, str(path)])
    except OSError as e:
        console.print(f"  [red]The editor didn't start: {escape(str(e))}[/red]")
        return False
    return True


def show_plan(rest: str) -> str:
    """
    /plan: show the latest plan, or work with it. Returns a request to send, or "".

        /plan               show the latest plan
        /plan list          the saved plans with their numbers
        /plan edit [n]      change a plan in your editor
        /plan run [n]       carry out a saved plan
        /plan <task>        switch to plan mode and plan this task
    """
    words, saved = rest.split(), plans.saved()
    what = words[0].lower() if words else "show"
    if what not in ("show", "list", "edit", "run") or len(words) > 2 or (len(words) == 2 and not words[1].isdigit()):
        permissions.set_mode("plan")
        console.print(f"[{COLOR}]✓ Mode: plan[/{COLOR}] [dim]({permissions.DESCRIBE['plan']})[/dim]")
        return rest
    if not saved:
        console.print("[dim]No plans yet for this project. Type /plan and what you want to do.[/dim]")
        return ""
    if what == "list":
        for n, path in enumerate(saved[:20], 1):
            console.print(f"  [bold]{n}[/bold]  {escape(path.stem)}", highlight=False)
        console.print("[dim]/plan show 2 shows one, /plan run 2 carries it out.[/dim]")
        return ""
    number = int(words[1]) if len(words) == 2 else 1
    if not 1 <= number <= len(saved):
        console.print(f"[red]There is no plan {number}. /plan list shows them.[/red]")
        return ""
    path = saved[number - 1]
    if what == "edit":
        edit_file(path)
        return ""
    text = plans.read(path)
    if what == "run":
        if not text:
            console.print("[red]That plan is empty.[/red]")
            return ""
        if permissions.mode() == "plan":
            permissions.set_mode("default")
            console.print("[dim]Plan mode is off, so the plan can be carried out. Ouro asks before each change.[/dim]")
        plans.accept(text)
        return f"Carry out this plan:\n\n{text}"
    console.print(Panel(Markdown(text), title=f"[bold {COLOR}]📋 {escape(path.stem)}[/bold {COLOR}]",
                        border_style=COLOR, padding=(1, 2)))
    console.print(f"[dim]{escape(str(path))}  ·  /plan run carries it out, /plan edit changes it[/dim]", highlight=False)
    return ""


def ask_about_plan(plan: str):
    """Show Ouro's plan and ask whether to carry it out. Returns (mode, feedback)."""
    console.print(Panel(Markdown(plan), title=f"[bold {COLOR}]📋 Ouro's plan[/bold {COLOR}]",
                        border_style=COLOR, padding=(1, 2)))
    path = plans.draft()
    if path:
        console.print(f"  [dim]Saved as {escape(str(path))}[/dim]", highlight=False)
    console.print("  [bold]a[/bold] = yes, and let file changes through   "
                  "[bold]y[/bold] = yes, ask about each change   "
                  + ("[bold]e[/bold] = edit it first   " if path else "") + "[bold]N[/bold] = no, keep planning")
    try:
        answer = console.input(f"  [bold {COLOR}]Carry out this plan? ❯ [/bold {COLOR}]").strip().lower()
        if path and answer in ("e", "edit"):
            if edit_file(path):
                return ask_about_plan(plans.read(path) or plan)     # show the new version and ask again
            return ask_about_plan(plan)
        if answer in ("a", "always"):
            return "accept-edits", ""
        if answer in ("y", "yes"):
            return "default", ""
        feedback = console.input(f"  [bold {COLOR}]What should change? ❯ [/bold {COLOR}]").strip()
    except EOFError:            # Ctrl+C: stop, don't approve
        return "plan", ""
    return "plan", feedback


def print_permissions() -> None:
    current = permissions.settings()
    console.print(f"[bold]Mode:[/bold] {permissions.mode()}  [dim]({permissions.DESCRIBE[permissions.mode()]})[/dim]")
    for kind in ("deny", "ask", "allow"):
        for rule in getattr(current, kind):
            console.print(f"  {kind:5}  {escape(rule.text)}  [dim]{escape(rule.source)}[/dim]", highlight=False)
    if not (current.deny or current.ask or current.allow):
        console.print("  [dim]No rules.[/dim]")
    for hook in current.hooks:
        console.print(f"  hook   {hook.event}{f' {escape(hook.rule.text)}' if hook.rule else ''}: {escape(hook.run)}", highlight=False)
    for name, config in current.servers.items():
        console.print(f"  mcp    {escape(mcp.describe(name, config))}", highlight=False)
    for pattern, command in current.checks.items():
        console.print(f"  check  {escape(pattern)}: {escape(command)}", highlight=False)
    for text in current.untrusted:
        console.print(f"  [yellow]not trusted, so not used:[/yellow] {escape(text)}", highlight=False)
    for problem in current.problems:
        console.print(f"  [yellow]⚠ {escape(problem)}[/yellow]", highlight=False)
    console.print("[dim]Settings files, later ones adding to earlier ones:[/dim]")
    for path in permissions.settings_files():
        console.print(f"  [dim]{'✓' if path.exists() else '·'} {escape(str(path))}[/dim]", highlight=False)


def switch_mode(name: str) -> None:
    if not name:
        console.print(f"[bold]Mode:[/bold] {permissions.mode()}  [dim]({permissions.DESCRIBE[permissions.mode()]})[/dim]")
        console.print(f"[dim]Modes: {', '.join(permissions.MODES)}. Shift+Tab switches too.[/dim]")
        return
    try:
        permissions.set_mode(name)
    except ValueError as e:
        console.print(f"[red]{escape(str(e))}[/red]")
        return
    console.print(f"[{COLOR}]✓ Mode: {name}[/{COLOR}] [dim]({permissions.DESCRIBE[name]})[/dim]")
    if name == "bypass":
        console.print("[yellow]Ouro now changes files and runs commands without asking. Only deny rules stop it.[/yellow]")


def save(agent) -> None:
    save_conversation(agent.memory.messages[1:], agent.memory.summary, agent.memory.summarized)


def print_memory() -> None:
    for scope, title in (("personal", "Your notes, for every project"), ("project", "Notes about this project")):
        console.print(f"[bold]{title}[/bold]  [dim]{escape(str(notes.file(scope)))}[/dim]", highlight=False)
        for n, fact in enumerate(notes.facts(scope), 1):
            console.print(f"  {n}  {escape(fact)}", highlight=False)
        if not notes.facts(scope):
            console.print("  [dim]none[/dim]")
    found = "in use" if project_notes() else "none"
    console.print(f"[bold]{NOTES_FILE}[/bold]  [dim]the project's own notes, shared with everyone: {found}[/dim]")


def edit_memory(command: str, rest: str) -> None:
    """/remember [personal] <fact> and /memory [forget [personal] <number>]"""
    if command == "/memory":
        words = rest.lower().split()
        if not words:
            print_memory()
            return
        scope = "personal" if "personal" in words else "project"
        if words[0] != "forget" or not words[-1].isdigit():
            console.print("[dim]Use /memory, /memory forget <number> or /memory forget personal <number>.[/dim]")
            return
        try:
            console.print(f"[dim]✓ Forgotten: {escape(notes.forget(scope, int(words[-1])))}[/dim]")
        except (ValueError, OSError) as e:
            console.print(f"[red]{escape(str(e))}[/red]")
        return
    scope, first, fact = "project", *(rest.split(maxsplit=1) + ["", ""])[:2]
    if first.lower() in notes.SCOPES:
        scope = first.lower()
    else:
        fact = rest
    try:
        new = notes.remember(fact, scope)
    except (ValueError, OSError) as e:
        console.print(f"[red]Not saved: {escape(str(e))}[/red]")
        return
    console.print(f"[dim]✓ {'Saved' if new else 'Already saved'} ({scope}). /memory shows all notes.[/dim]")


def compact(agent) -> None:
    before = agent.memory.used()
    try:
        with console.status(f"[{COLOR}]Summarizing...[/{COLOR}]"), ctrl_c_interrupts():
            done = agent.compact(everything=True)
    except KeyboardInterrupt:
        console.print("[yellow]■ Stopped. Nothing changed.[/yellow]")
        return
    if not done:
        console.print("[dim]Nothing changed: there is nothing new to summarize, or the model gave no summary.[/dim]")
        return
    save(agent)
    console.print(Panel(Markdown(agent.memory.summary), title="[bold]Summary[/bold]", border_style="dim", padding=(0, 1)))
    console.print(f"[dim]✓ About {before:,} → {agent.memory.used():,} tokens. /rewind can still go back.[/dim]")


def attach_files(message: str) -> str:
    """Add the files mentioned with @ to a message, and say which ones."""
    message, names, problems = attach.expand(message)
    if names:
        console.print(f"[dim]📎 {escape(', '.join(names))}[/dim]", highlight=False)
    for problem in problems:
        console.print(f"[yellow]⚠ {escape(problem)}[/yellow]", highlight=False)
    return message


_declined = set()       # settings the user said no to, so they aren't asked about at every prompt


def ask_trust(can_ask: bool = True) -> bool:
    """
    Ask before a project's settings may loosen anything or run commands: they
    may have come with the project. Returns True if the user agreed.
    """
    current = permissions.settings()
    shown = tuple(sorted(current.waiting.items()))
    if not current.untrusted or shown in _declined:
        return False
    if not can_ask:
        console.print("[yellow]⚠ Some settings of this project were ignored, because you haven't agreed to them yet. "
                      "Start ouro in this folder to see them.[/yellow]")
        return False
    console.print(Panel("\n".join(escape(text) for text in current.untrusted),
                        title="[bold yellow]⚠ This project's settings want to[/bold yellow]", border_style="yellow"))
    for path in current.waiting:
        console.print(f"  [dim]{escape(path)}[/dim]", highlight=False)
    try:
        agreed = console.input("  [bold yellow]Do you trust them? (y/N) ❯ [/bold yellow]").strip().lower() in ("y", "yes")
    except EOFError:
        agreed = False
    if agreed:
        permissions.trust(current)
        return True
    _declined.add(shown)
    console.print("  [dim]Ignored. Everything else in the file still counts. /permissions shows what is in use.[/dim]")
    return False


COMMANDS = tuple(sorted((
    "/approvals", "/clear", "/compact", "/cwd", "/help", "/memory", "/mode", "/permissions", "/plan", "/proof",
    "/remember", "/review", "/rewind", "/security-review", "/tools", "/undo", *commands.HANDLERS)))


class InputCompleter(Completer):
    """Suggests commands after / and project files after @."""

    def __init__(self):
        self._files = []

    def refresh(self) -> None:
        """Forget the file list; it is read again at the next @."""
        self._files = []

    def get_completions(self, document, complete_event):
        before = document.text_before_cursor
        if before.startswith("/") and " " not in before:
            own = {f"/{name}" for kind in ("commands", "skills") for name in extend.find(kind)[0]}
            for command in sorted(own.union(COMMANDS)):
                if command.startswith(before.lower()):
                    yield Completion(command, start_position=-len(before))
            return
        word = before.split()[-1] if before and not before[-1].isspace() else ""
        if not word.startswith("@"):
            return
        self._files = self._files or repo_map.files()
        typed = word[1:].lower().replace("\\", "/")
        found = [f for f in self._files if typed in f.lower()]
        found.sort(key=lambda f: (not f.rsplit("/", 1)[-1].lower().startswith(typed), len(f)))
        for name in found[:12]:
            text = f'@"{name}"' if " " in name else f"@{name}"
            yield Completion(text, start_position=-len(word), display=name)


def rewind(agent, checkpoints: list) -> str:
    """
    /rewind: go back to before an earlier message. Returns that message, to put
    back in the input line, or "" if the conversation stayed as it was.
    """
    if not checkpoints:
        console.print("[dim]Nothing to rewind to yet in this session.[/dim]")
        return ""
    shown = checkpoints[-9:]
    console.print("[bold]Go back to before which message?[/bold]")
    for n, point in enumerate(shown, 1):
        console.print(f"  [bold]{n}[/bold]  {escape(_one_line(point['text'], 90))}", highlight=False)
    try:
        choice = console.input(f"  [bold {COLOR}]Number (Enter cancels) ❯ [/bold {COLOR}]").strip()
        if not choice.isdigit() or not 1 <= int(choice) <= len(shown):
            console.print("[dim]Nothing changed.[/dim]")
            return ""
        point = shown[int(choice) - 1]
        console.print("  [bold]1[/bold] code and conversation   [bold]2[/bold] conversation only   [bold]3[/bold] code only")
        what = console.input(f"  [bold {COLOR}]Rewind what? ❯ [/bold {COLOR}]").strip()
    except EOFError:
        return ""
    if what not in ("1", "2", "3"):
        console.print("[dim]Nothing changed.[/dim]")
        return ""
    del checkpoints[checkpoints.index(point):]
    if what in ("1", "3"):
        result = undo_history.undo_to(point["undo"])
        for name in result["restored"]:
            console.print(f"[green]✓ Restored {escape(name)}[/green]")
        for name in result["deleted"]:
            console.print(f"[green]✓ Removed {escape(name)}, which Ouro had created[/green]")
        for name in result["kept"]:
            console.print(f"[yellow]Left {escape(name)} alone: it was changed again since[/yellow]")
        if not any(result.values()):
            console.print("[dim]No file changes to take back.[/dim]")
        console.print("[dim]Changes made by commands can't be taken back.[/dim]")
    if what in ("1", "2"):
        agent.memory.rewind(point["messages"])
        save(agent)
        console.print("[dim]✓ The conversation is back to before that message. It's in the input line again.[/dim]")
        return point["text"]
    return ""


def print_todos(raw: str) -> None:
    """The to-do list as a checklist: done items struck through, the current one bold."""
    try:
        result = json.loads(raw)
    except ValueError:
        return
    if result.get("status") != "success":
        return
    styles = {"completed": "dim strike", "in_progress": "bold", "pending": ""}
    for item in result.get("todos", []):
        console.print(Text.assemble(
            "    ", (todos.MARKS[item["status"]] + " ", "green" if item["status"] == "completed" else COLOR),
            (item["content"], styles[item["status"]])), highlight=False)


def print_diff(raw: str) -> None:
    try:
        result = json.loads(raw)
    except ValueError:
        return
    if result.get("diff") and result["diff"] != "No changes made.":
        console.print(f"    [bold blue]↳ {escape(str(result.get('path', '')))}[/bold blue]")
        console.print(format_diff(result["diff"]))


def print_checks(raw: str) -> None:
    """Problems the automatic check found after a file change. Ouro sees them too."""
    try:
        found = json.loads(raw).get("checks") or []
    except (ValueError, AttributeError):
        return
    for problem in found:
        console.print(f"    [yellow]⚠ {escape(str(problem))}[/yellow]", highlight=False)


def print_hook_failures(raw: str) -> None:
    if '"hooks_failed"' not in raw:
        return
    try:
        found = json.loads(raw).get("hooks_failed")
    except (ValueError, AttributeError):
        return
    if found:
        console.print(f"    [yellow]⚠ {escape(str(found))}[/yellow]", highlight=False)


def strength_lines(found) -> list:
    """How many deliberate mistakes the test noticed, for the proof card."""
    if not found:
        return []
    if not found["tried"]:
        return [Text(f"Strength not checked: {found['note']}.", style="dim"), Text("")]
    good = found["noticed"] == found["tried"]
    return [
        Text(f"Strength: the test noticed {found['noticed']} of {found['tried']} mistakes made on purpose",
             style="green" if good else "yellow"),
        *(Text(f"  not noticed: {missed}", style="yellow") for missed in found["missed"]),
        Text(""),
    ]


def save_proof(name: str = "") -> None:
    """/proof: write the report of the last proof into the project."""
    report = proof.last_report()
    if not report:
        console.print("[dim]There is no finished proof yet. Ouro makes one when it fixes a bug or adds a feature with a test.[/dim]")
        return
    name = name or "ouro-proof.md"
    try:
        path = resolve_path(name)
        if not path.lower().endswith(".md"):
            raise ValueError("the report is a Markdown file, so its name must end in .md")
        if os.path.exists(path):
            with open(path, encoding="utf-8", errors="replace") as f:
                if f.readline().strip() != proof.REPORT_TITLE:
                    raise ValueError(f"{name} already exists and isn't a proof report; choose another name")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(report)
    except (OSError, ValueError, SecurityError) as e:
        console.print(f"[red]Not saved: {escape(str(e))}[/red]")
        return
    console.print(f"[green]✓ Saved {escape(name)}[/green] [dim]Paste it into a pull request, or share the file.[/dim]")


def run_review(focus: str = ""):
    """A second agent looks for mistakes in the changes. Returns its answer, or None."""
    text, files = review.changes(undo_history.originals())
    if not files:
        console.print("[dim]There is nothing to review: no changes since the last commit, and none by Ouro in this session.[/dim]")
        return None
    console.print(f"[dim]🔎 Reviewing {len(files)} changed file{'s' if len(files) != 1 else ''}: "
                  f"{escape(_one_line(', '.join(files), 90))}[/dim]", highlight=False)
    worker, answer = None, None
    try:
        with console.status(f"[{COLOR}]Reviewing...[/{COLOR}]"), ctrl_c_interrupts():
            set_approver(lambda name, args: False)      # it only reads; nothing here needs a yes
            worker = WorkerAgent("explore")
            for event in worker.chat(review.task(text, focus)):
                if event.type == "tool_call":
                    print_tool_call(event.tool_name, event.tool_args or {})
                elif event.type == "answer":
                    answer = event.content
                elif event.type == "error":
                    print_error(event.content)
                elif event.type == "stats":
                    console.print(f"[dim]{format_stats(event.content or {})}[/dim]")
    except KeyboardInterrupt:
        if worker:
            worker.stop()
        console.print("[yellow]■ Stopped.[/yellow]")
        return None
    except Exception as e:
        print_error(f"The review failed: {e}")
        return None
    return answer


def review_in_conversation(agent, focus: str = "", security: bool = False) -> None:
    answer = run_review("\n".join(filter(None, [review.SECURITY if security else "", focus])))
    if not answer:
        return
    print_answer(answer, COLOR)
    agent.memory.add_message("user", "[Ouro] I had a second agent review the current changes"
                             + (" for security problems" if security else "")
                             + (f", with a focus on: {focus}" if focus else "") + ". Its answer follows.")
    agent.memory.add_message("assistant", f"The review says:\n\n{answer}")
    save(agent)
    console.print("[dim]A reviewer can be wrong. Tell Ouro what to do, such as \"fix 1 and 3\".[/dim]")


def print_proof(raw: str) -> None:
    """The test's result before and after the fix, as Ouro saw it."""
    try:
        result = json.loads(raw)
    except ValueError:
        return
    if result.get("status") != "success":
        return
    red = Text.assemble(("✗ before the change  ", "bold red"), _one_line(result["before"], 100))
    if result["stage"] == "before":
        console.print(Padding(red, (0, 4)))
        return
    console.print(Panel(
        Text("\n").join([
            red,
            Text.assemble(("✓ after the change   ", "bold green"), _one_line(result["after"], 100)),
            Text(""),
            *strength_lines(result.get("strength")),
            Text(f"Test     {result['command']}", style="dim"),
            Text(f"Changed  {', '.join(result['changed']) or 'no files through the file tools'}", style="dim"),
            Text("The same test ran both times. /proof saves a report.", style="dim"),
        ]),
        title=f"[bold green]🧪 Proven{' feature' if result.get('kind') == 'feature' else ''}[/bold green]", border_style="green", padding=(0, 2),
    ))


def connect_servers() -> bool:
    """Connect to the MCP servers and wait a moment for those still starting. False if the user stopped that."""
    mcp.sync(permissions.settings().servers)
    try:
        if mcp.connecting():
            with console.status(f"Connecting to {', '.join(mcp.connecting())}..."):
                mcp.wait(commands.WAIT_FOR_SERVERS)
        else:
            mcp.wait(0)
    except KeyboardInterrupt:
        console.print("[yellow]■ Stopped.[/yellow]")
        return False
    for server in mcp.servers():
        if server.state != "ready" and (server.name, server.problem) not in _reported:
            _reported.add((server.name, server.problem))
            console.print(f"[yellow]⚠ MCP server {escape(server.name)}: {escape(server.problem or 'still connecting')}[/yellow]",
                          highlight=False)
    return True


_reported = set()       # problems with servers that were shown already


def run_request(agent: Agent, user_input: str, color: str, approve_call=None, can_ask: bool = True,
                show_answer=print_answer, on_event=None) -> bool:
    """
    Run one request and show it as it happens. Ctrl+C stops it and leaves a
    conversation that can go on. Returns True if it ended with an answer.

    approve_call(tool_name, args) decides on calls that need approval; by
    default the user is asked. can_ask=False means nobody can answer questions.
    on_event(event) gets everything that happens, for programs that read along.
    """
    if not connect_servers():
        return False
    approve_call = approve_call or (lambda name, args: approvals.allows(name, args) or approve_tool_call(name, args))
    reply = ""          # the text of the current step so far
    answered = False

    def thinking(text="Thinking..."):
        return Spinner("dots2", text=f" [{color}]{text}[/{color}]")

    with Live(thinking(), console=console, refresh_per_second=12, transient=True) as live:

        @contextmanager
        def paused():
            """The live area would overwrite anything else that is printed."""
            live.stop()
            yield
            live.start()

        def approve(tool_name, args):
            with paused():
                return approve_call(tool_name, args)

        def ask(questions):
            with paused():
                return ask_questions(questions)

        def plan(text):
            with paused():
                return ask_about_plan(text)

        set_approver(approve)
        set_change_listener(undo_history.before_change)
        set_question_handler(ask if can_ask else None)
        set_plan_handler(plan if can_ask else None)

        try:
            with ctrl_c_interrupts():
                for event in agent.chat(user_input):
                    if on_event:
                        on_event(event)
                    if event.type == "text":
                        reply += event.content
                        if reply.strip():
                            live.update(LiveReply(reply, color))

                    elif event.type == "text_reset":
                        reply = ""
                        live.update(thinking())

                    elif event.type == "tool_call":
                        with paused():
                            if reply.strip():       # what it said before using the tool
                                console.print(Padding(Markdown(reply), (0, 2)))
                            print_tool_call(event.tool_name, event.tool_args or {})
                        reply = ""
                        live.update(thinking(f"{TOOL_ICONS.get(event.tool_name, '🔩')} {event.tool_name}..."))

                    elif event.type == "tool_result":
                        with paused():
                            if event.tool_name == "edit_file":
                                print_diff(event.content)
                                print_checks(event.content)
                            elif event.tool_name == "write_file":
                                print_checks(event.content)
                            elif event.tool_name == "spawn_agent":
                                print_worker_result(event.content)
                            elif event.tool_name == "prove_fix":
                                print_proof(event.content)
                            elif event.tool_name == "todo_write":
                                print_todos(event.content)
                            print_hook_failures(event.content)
                            print_tool_result_summary(event.tool_name, event.content)
                        live.update(thinking())

                    elif event.type == "info":
                        with paused():
                            console.print(f"[dim yellow]ℹ {escape(str(event.content))}[/dim yellow]")

                    elif event.type == "stats":
                        live.stop()
                        console.print(f"[dim]{format_stats(event.content or {})}[/dim]")

                    elif event.type == "answer":
                        live.stop()
                        show_answer(event.content, color)
                        if proof.current.started and not proof.current.done:
                            console.print("[bold yellow]🧪 Not proven:[/bold yellow] the failing test was not shown to pass.")
                        answered = True

                    elif event.type == "error":
                        live.stop()
                        print_error(event.content)
        except KeyboardInterrupt:
            live.stop()
            agent.stop()
            if reply.strip() and not answered:
                console.print(Padding(Markdown(reply), (0, 2)))
            console.print("[yellow]■ Stopped.[/yellow] [dim]Tell Ouro what to do instead, or /undo its file changes.[/dim]")
            answered = False
        finally:
            undo_history.end_request()
            save(agent)
    return answered


def continue_conversation(agent: Agent) -> bool:
    """Load this project's last conversation into the agent."""
    path = last_file()
    messages = load_conversation(path)
    if not messages:
        console.print("[yellow]There is no earlier conversation in this folder, so this is a new one.[/yellow]")
        return False
    agent.memory.restore(messages)
    agent.memory.set_summary(*load_summary(path))
    use(path)
    agent.memory.finish_stopped_request()       # in case Ouro was closed half-way
    last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    console.print(f"[dim]↻ Continuing. Your last message was:[/dim] {escape(_one_line(last, 80))}")
    return True


def review_once(focus: str) -> int:
    """`ouro --review`: review the changes and quit. The answer goes to standard output."""
    global console
    console = Console(stderr=True)
    permissions.start()
    stopped = stops()
    answer = run_review(focus)
    if answer:
        print(answer, flush=True)
    return 0 if answer else 130 if stops() != stopped else 1


def _proof_data():
    """The proof of this request for programs, or None."""
    now = proof.current
    if not now.started:
        return None
    return {"proven": now.done, "kind": now.kind, "command": now.command, "tests": list(now.tests),
            "before": now.before, "after": now.after, "changed": list(now.changed), "strength": now.strength}


def _changed_files() -> list:
    """Files that Ouro's file tools left different from how they were."""
    def differs(name, before):
        try:
            with open(resolve_path(name), "rb") as f:
                return f.read() != before
        except (OSError, SecurityError):
            return before is not None
    return sorted(name for name, before in undo_history.originals().items() if differs(name, before))


class Report:
    """
    `--output-format`: what a program gets on standard output.

        json         one object at the end
        stream-json  one object per line while it works; the last one, of type "result", is the same object
    """

    def __init__(self, format: str):
        self.format = format
        self.answer, self.errors, self.usage = "", [], {}

    def _print(self, data: dict) -> None:
        print(json.dumps(data, ensure_ascii=False, default=str), flush=True)

    def event(self, event) -> None:
        if event.type == "answer":
            self.answer = event.content
        elif event.type == "error":
            self.errors.append(str(event.content))
        elif event.type == "stats":
            self.usage = event.content or {}
        if self.format != "stream-json" or event.type in ("stats", "answer", "text_reset"):
            return
        data = {"type": event.type}
        if event.type in ("tool_call", "tool_result"):
            data.update(id=event.tool_id, tool=event.tool_name)
        if event.type == "tool_call":
            data["args"] = event.tool_args
        elif event.type == "tool_result":
            data["result"] = format_for_model(event.tool_name, event.content)
        else:
            data["text"] = str(event.content)
        self._print(data)

    def finish(self, code: int, refused: list) -> int:
        """Print the result. Returns the exit code."""
        status = {0: "done", 130: "stopped"}.get(code, "refused" if refused else "failed")
        self._print({
            "type": "result", "status": status, "exit_code": code, "answer": self.answer,
            "error": "\n".join(self.errors) or None, "refused": sorted(set(refused)),
            "files_changed": _changed_files(), "proof": _proof_data(), "model": Config.MODEL_ID, "usage": self.usage})
        return code


def run_once(task: str, allow_all: bool, resume: bool, mode: str = None, output: str = "text") -> int:
    """
    `ouro -p "task"`: do one task and quit. The answer goes to standard output
    and everything else to standard error, so scripts can use the answer.
    Returns the exit code: 0 done, 1 not done or not allowed to finish, 130 stopped.
    """
    global console
    console = Console(stderr=True)
    report = Report(output) if output != "text" else None
    can_ask = report is None and sys.stdin is not None and sys.stdin.isatty()
    refused = []

    def end(code: int, problem: str = "") -> int:
        if report is None:
            return code
        if problem:
            report.errors.append(problem)
        return report.finish(code, refused)

    if ask_trust(can_ask):
        console.print("[dim]✓ Trusted.[/dim]")
    settings = permissions.start("bypass" if allow_all else mode)
    for problem in settings.problems:
        console.print(f"[yellow]⚠ {escape(problem)}[/yellow]", highlight=False)

    def approve(tool_name, args):
        if approvals.allows(tool_name, args):
            return True
        if can_ask:
            return approve_tool_call(tool_name, args)
        if tool_name != "remember":     # the task itself is done without it
            refused.append(tool_name)
        return False

    try:
        with ctrl_c_interrupts():
            agent = Agent(stream=True)
    except KeyboardInterrupt:
        return end(130)
    except Exception as e:
        print_error(f"{e}\nOuro reads its settings from {ENV_FILE}")
        return end(1, str(e))
    new_conversation()
    if resume:
        continue_conversation(agent)

    stopped = stops()
    answered = run_request(agent, attach_files(extend.expand(task) or task), COLOR, approve_call=approve, can_ask=can_ask,
                           show_answer=lambda text, color: print(text, flush=True) if report is None else None,
                           on_event=report.event if report else None)
    if refused:
        console.print("[yellow]Ouro needed to change files or run commands, and nobody was there to allow it. "
                      "Use --yes to allow everything.[/yellow]")
    if stops() != stopped:
        return end(130)
    return end(0 if answered and not refused else 1)


# ─────────────────────────────────────────────
#  Main Loop
# ─────────────────────────────────────────────

async def main_loop(resume: bool = False, mode: str = None):
    all_schemas = get_all_tool_schemas(refresh=True)
    ask_trust()
    settings = permissions.start(mode)
    print_banner(tool_count=len(all_schemas))
    for problem in settings.problems:
        console.print(f"[yellow]⚠ {escape(problem)}[/yellow]", highlight=False)
    try:
        agent = Agent(stream=True)
    except Exception as e:
        console.print(f"[bold red]Initialization Error:[/bold red] {e}")
        console.print(f"[dim]Ouro reads its settings from {ENV_FILE}[/dim]")
        return

    new_conversation()
    if resume:
        continue_conversation(agent)

    keys = KeyBindings()

    @keys.add("s-tab")
    def _(event):
        permissions.next_mode()
        event.app.invalidate()

    def prompt_text():
        current = permissions.mode()
        badge = [("class:mode", f"{current} ")] if current != "default" else []
        return [("class:prompt", f"\n[{datetime.now().strftime('%H:%M')}] "), *badge, ("class:prompt", "❯ ")]

    def toolbar():
        current = permissions.mode()
        return f" {current}: {permissions.DESCRIBE[current]}  ·  shift+tab to change  ·  context {agent.memory.fill():.0%} full"

    completer = InputCompleter()
    session = PromptSession(
        completer=ThreadedCompleter(completer),     # listing files must not hold up typing
        history=InMemoryHistory(),
        auto_suggest=AutoSuggestFromHistory(),
        key_bindings=keys,
        bottom_toolbar=toolbar,
    )
    checkpoints = []        # for /rewind: where each request of this session started
    typed = ""              # put back in the input line after /rewind


    while True:
        try:
            ask_trust()         # the settings may have changed
            mcp.sync(permissions.settings().servers)
            user_input = await session.prompt_async(prompt_text, style=prompt_style, default=typed)
            typed = ""
            written = user_input = user_input.strip()

            if not user_input:
                continue

            # ── Slash Commands ───────────────────────────────────────
            if user_input.lower() in ("exit", "quit"):
                console.print("\n[dim]Goodbye. 👋[/dim]\n")
                break

            if user_input.lower() == "/help":
                print_help()
                continue

            if user_input.lower() == "/cwd":
                console.print(f"[dim]Working dir: {os.getcwd()}[/dim]")
                continue

            if user_input.lower() == "/tools":
                print_tools_table(agent.tools)
                continue

            if user_input.lower() == "/undo":
                print_undo()
                continue

            if user_input.lower() == "/rewind":
                typed = rewind(agent, checkpoints)
                continue

            if user_input.lower().split()[0] == "/mode":
                switch_mode(user_input.split()[1].lower() if len(user_input.split()) > 1 else "")
                continue

            if user_input.lower() == "/permissions":
                print_permissions()
                continue

            if user_input.lower().split()[0] == "/approvals":
                if user_input.lower().split()[1:] == ["clear"]:
                    approvals.clear()
                    console.print("[dim]✓ Ouro will ask about everything again.[/dim]")
                else:
                    print_approvals()
                continue

            if user_input.lower().split()[0] in ("/remember", "/memory"):
                command, _, rest = user_input.partition(" ")
                edit_memory(command.lower(), rest.strip())
                continue

            if user_input.lower().split()[0] in ("/review", "/security-review"):
                command, _, rest = user_input.partition(" ")
                review_in_conversation(agent, rest.strip(), security=command.lower() == "/security-review")
                continue

            if user_input.lower().split()[0] in commands.HANDLERS:
                command, _, rest = user_input.partition(" ")
                before = agent.memory.messages
                user_input = commands.HANDLERS[command.lower()](agent, rest.strip(), console)
                if agent.memory.messages is not before:         # /resume: the old places are gone
                    checkpoints.clear()
                if not user_input:
                    continue

            if user_input.lower().split()[0] == "/plan":
                user_input = show_plan(user_input[len("/plan"):].strip())
                if not user_input:
                    continue

            if user_input.lower().split()[0] == "/proof":
                save_proof(user_input[len("/proof"):].strip())
                continue

            if user_input.lower() == "/compact":
                compact(agent)
                continue

            if user_input.lower() == "/clear":
                agent.clear_memory()
                forget_conversation()
                console.print("[dim]✓ Conversation history cleared.[/dim]")
                continue



            # The user's own commands and skills
            if re.fullmatch(r"/[\w-]+", user_input.split()[0]):
                expanded = extend.expand(user_input)
                if expanded is None:
                    console.print(f"[red]There is no command {escape(user_input.split()[0])}.[/red] [dim]/help shows them all.[/dim]")
                    continue
                user_input = expanded

            # ── Agent Chat ───────────────────────────────────────────
            console.print("")
            checkpoints.append({"text": written, "messages": len(agent.memory.messages),
                                "undo": undo_history.count()})
            run_request(agent, attach_files(user_input), COLOR)
            completer.refresh()

        except KeyboardInterrupt:
            console.print("\n[dim](Use 'exit' to quit)[/dim]")
            continue
        except EOFError:
            console.print("\n[dim]Goodbye. 👋[/dim]\n")
            break
        except Exception as e:
            console.print(f"[bold red]Unexpected Error:[/bold red] {e}")

# ─────────────────────────────────────────────
#  Entry Point
# ─────────────────────────────────────────────

def parse_args():
    parser = argparse.ArgumentParser(
        prog="ouro",
        description="Ouro — a coding agent that lives in your terminal",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  ouro                              # use current directory\n"
            "  ouro --workdir D:\\my-project     # operate on another project\n"
            "  ouro -C ..\\other-repo\n"
            "  ouro --continue                   # go on with the last conversation here\n"
            "  ouro -p \"explain this project\"   # do one task and quit\n"
            "  ouro -p \"fix the tests\" --yes    # the same, without asking for approval\n"
        ),
    )
    # NOTE: --workdir / -C is intentionally re-declared here so it shows up
    # in --help, but the actual chdir happens earlier (before any imports).
    parser.add_argument(
        "--workdir", "-C",
        metavar="DIR",
        help="Run against this project directory instead of cwd.",
    )
    parser.add_argument(
        "--mode",
        choices=permissions.MODES,
        help="Permission mode to start in (default: from your settings, else 'default').",
    )
    parser.add_argument(
        "--continue", "-c",
        dest="resume", action="store_true",
        help="Go on with the last conversation in this folder.",
    )
    parser.add_argument(
        "--prompt", "-p",
        metavar="TASK",
        help="Do one task, print the answer and quit.",
    )
    parser.add_argument(
        "--yes", "-y",
        action="store_true",
        help="With -p: change files and run commands without asking. Only for projects you trust.",
    )
    parser.add_argument(
        "--output-format", choices=("text", "json", "stream-json"), default="text",
        help="With -p: print the answer as text, one JSON object with all results, or one JSON object per step.",
    )
    parser.add_argument(
        "--review",
        nargs="?", const="", metavar="FOCUS",
        help="Have an agent look for mistakes in the changes since the last commit, print them and quit.",
    )
    parser.add_argument("--doctor", action="store_true",
                        help="Check the key, the model and the settings, and say how to fix what's wrong.")
    parser.add_argument("--version", action="version", version=f"ouro {__version__}")
    args = parser.parse_args()
    if args.yes and args.prompt is None:
        parser.error("--yes only works together with -p")
    if args.output_format != "text" and args.prompt is None:
        parser.error("--output-format only works together with -p")
    if args.review is not None and args.prompt is not None:
        parser.error("use either --review or -p")
    if args.prompt is not None and not args.prompt.strip():
        parser.error("-p needs a task")
    return args


def main_sync():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    if args.doctor:
        sys.exit(1 if commands.doctor(None, "", console) else 0)
    if args.review is not None:
        sys.exit(review_once(args.review))
    if args.prompt is not None:
        sys.exit(run_once(args.prompt, allow_all=args.yes, resume=args.resume, mode=args.mode,
                          output=args.output_format))
    asyncio.run(main_loop(resume=args.resume, mode=args.mode))

if __name__ == "__main__":
    main_sync()
