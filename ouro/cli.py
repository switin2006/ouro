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
import signal
from contextlib import contextmanager
from datetime import datetime
from typing import Optional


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

from ouro import __version__
from ouro.main import Agent, AgentEvent, Config
from ouro.agents.router import route_persona
from ouro.session import (
    Approvals, UndoHistory, forget_conversation, load_conversation, save_conversation,
)
from ouro.tool_registry import get_all_tool_schemas, set_approver, set_question_handler
from ouro.utils import proof
from ouro.utils.prompts import NOTES_FILE, project_notes
from ouro.utils.stop import stops, wait_for

# ─────────────────────────────────────────────
#  Console & Style
# ─────────────────────────────────────────────
console = Console()

prompt_style = Style.from_dict({
    "prompt": "#00d7ff bold",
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
    "grep_tool":        "🔎",
    "web_search":       "🌐",
    "fetch_url":        "🌍",
    "question_tool":    "❓",
    "plan":             "🗺️ ",
    "code_exec":        "🐍",
    "spawn_agent":      "🤖",
    "prove_fix":        "🧪",
}

PERSONA_COLORS = {
    "coder":    "#a78bfa",   # purple
    "debugger": "#f97316",   # orange
    "default":  "#22d3ee",   # cyan
}

def _persona_color(persona: str) -> str:
    return PERSONA_COLORS.get(persona, "#22d3ee")


def print_banner(persona: str, tool_count: int = 0, auto_routed: bool = False):
    color = _persona_color(persona)
    console.print(f"[bold {color}]{BANNER}[/bold {color}]")
    notes = f"   [bold white]Notes:[/bold white] [dim]{NOTES_FILE}[/dim]" if project_notes() else ""
    route_note = "  [dim](auto-routed)[/dim]" if auto_routed else ""
    console.print(
        Panel.fit(
            f"[bold white]Model:[/bold white] [dim]{Config.MODEL_ID}[/dim]   "
            f"[bold white]Persona:[/bold white] [{color}]{persona.upper()}[/{color}]{route_note}   "
            f"[bold white]Tools:[/bold white] [dim]{tool_count or '?'} loaded[/dim]\n"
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
            badge = "[yellow]⏸ not yet: show the bug with a failing test first[/yellow]"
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
    table.add_row("/approvals",         "Show what you always allow; '/approvals clear' resets it")
    table.add_row("/clear",             "Clear conversation history")
    table.add_row("/persona <name>",    "Switch persona: coder | debugger | default")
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
            console.print("[dim]The same command runs again after the fix, without asking.[/dim]")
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
    persona, answer = result.get("worker_persona", "?"), result.get("answer", "")
    color = _persona_color(persona)
    console.print(Panel(
        Text(answer[:400] + "..." if len(answer) > 400 else answer),
        title=f"[bold {color}]🤖 Worker [{persona.upper()}]  {result.get('tool_calls_made', 0)} tool calls[/bold {color}]",
        border_style=color, padding=(0, 1),
    ))


def print_diff(raw: str) -> None:
    try:
        result = json.loads(raw)
    except ValueError:
        return
    if result.get("diff") and result["diff"] != "No changes made.":
        console.print(f"    [bold blue]↳ {escape(str(result.get('path', '')))}[/bold blue]")
        console.print(format_diff(result["diff"]))


def print_proof(raw: str) -> None:
    """The test's result before and after the fix, as Ouro saw it."""
    try:
        result = json.loads(raw)
    except ValueError:
        return
    if result.get("status") != "success":
        return
    red = Text.assemble(("✗ before the fix  ", "bold red"), _one_line(result["before"], 100))
    if result["stage"] == "before":
        console.print(Padding(red, (0, 4)))
        return
    console.print(Panel(
        Text("\n").join([
            red,
            Text.assemble(("✓ after the fix   ", "bold green"), _one_line(result["after"], 100)),
            Text(""),
            Text(f"Test     {result['command']}", style="dim"),
            Text(f"Changed  {', '.join(result['changed']) or 'no files through the file tools'}", style="dim"),
            Text("The test itself stayed the same.", style="dim"),
        ]),
        title="[bold green]🧪 Proven[/bold green]", border_style="green", padding=(0, 2),
    ))


def run_request(agent: Agent, user_input: str, color: str, approve_call=None, can_ask: bool = True,
                show_answer=print_answer) -> bool:
    """
    Run one request and show it as it happens. Ctrl+C stops it and leaves a
    conversation that can go on. Returns True if it ended with an answer.

    approve_call(tool_name, args) decides on calls that need approval; by
    default the user is asked. can_ask=False means nobody can answer questions.
    """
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
                approved = approve_call(tool_name, args)
            if approved:
                undo_history.before_change(tool_name, args)
            return approved

        def ask(questions):
            with paused():
                return ask_questions(questions)

        set_approver(approve)
        set_question_handler(ask if can_ask else None)

        try:
            with ctrl_c_interrupts():
                for event in agent.chat(user_input):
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
                            elif event.tool_name == "spawn_agent":
                                print_worker_result(event.content)
                            elif event.tool_name == "prove_fix":
                                print_proof(event.content)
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
            save_conversation(agent.memory.messages[1:])
    return answered


def continue_conversation(agent: Agent) -> bool:
    """Load this project's last conversation into the agent."""
    messages = load_conversation()
    if not messages:
        console.print("[yellow]There is no earlier conversation in this folder, so this is a new one.[/yellow]")
        return False
    agent.memory.restore(messages)
    agent.memory.finish_stopped_request()       # in case Ouro was closed half-way
    last = next((m["content"] for m in reversed(messages) if m["role"] == "user"), "")
    console.print(f"[dim]↻ Continuing. Your last message was:[/dim] {escape(_one_line(last, 80))}")
    return True


def run_once(task: str, persona: str, allow_all: bool, resume: bool) -> int:
    """
    `ouro -p "task"`: do one task and quit. The answer goes to standard output
    and everything else to standard error, so scripts can use the answer.
    Returns the exit code: 0 done, 1 not done or not allowed to finish, 130 stopped.
    """
    global console
    console = Console(stderr=True)
    can_ask = sys.stdin is not None and sys.stdin.isatty()
    refused = []

    def approve(tool_name, args):
        if allow_all or approvals.allows(tool_name, args):
            return True
        if can_ask:
            return approve_tool_call(tool_name, args)
        refused.append(tool_name)
        return False

    try:
        with ctrl_c_interrupts():
            if persona == "auto":
                persona, _ = wait_for(lambda: route_persona(task))
            agent = Agent(persona=persona, stream=True)
    except KeyboardInterrupt:
        return 130
    except Exception as e:
        print_error(f"{e}\nOuro reads its settings from {ENV_FILE}")
        return 1
    if resume:
        continue_conversation(agent)

    stopped = stops()
    answered = run_request(agent, task, _persona_color(persona), approve_call=approve, can_ask=can_ask,
                           show_answer=lambda text, color: print(text, flush=True))
    if refused:
        console.print("[yellow]Ouro needed to change files or run commands, and nobody was there to allow it. "
                      "Use --yes to allow everything.[/yellow]")
    if stops() != stopped:
        return 130
    return 0 if answered and not refused else 1


# ─────────────────────────────────────────────
#  Main Loop
# ─────────────────────────────────────────────

async def main_loop(persona: str = "auto", resume: bool = False):
    all_schemas   = get_all_tool_schemas(refresh=True)
    tool_count    = len(all_schemas)
    auto_mode     = (persona == "auto")
    current_persona = "coder" if auto_mode else persona

    print_banner(current_persona, tool_count=tool_count)



    agent: Optional[Agent] = None
    if not auto_mode or resume:
        try:
            agent = Agent(persona=current_persona, stream=True)
        except Exception as e:
            console.print(f"[bold red]Initialization Error:[/bold red] {e}")
            console.print(
                f"[dim]Ouro reads its settings from {ENV_FILE}[/dim]"
            )
            return

    if resume:
        continue_conversation(agent)

    session = PromptSession(
        history=InMemoryHistory(),
        auto_suggest=AutoSuggestFromHistory(),
    )


    while True:
        try:
            ts = datetime.now().strftime("%H:%M")
            prompt_text = [
                ("class:prompt", f"\n[{ts}] ❯ "),
            ]
            user_input = await session.prompt_async(prompt_text, style=prompt_style)
            user_input = user_input.strip()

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
                print_tools_table(agent.tools if agent else all_schemas)
                continue

            if user_input.lower() == "/undo":
                print_undo()
                continue

            if user_input.lower().split()[0] == "/approvals":
                if user_input.lower().split()[1:] == ["clear"]:
                    approvals.clear()
                    console.print("[dim]✓ Ouro will ask about everything again.[/dim]")
                else:
                    print_approvals()
                continue

            if user_input.lower() == "/clear":
                if agent:
                    agent.clear_memory()
                forget_conversation()
                console.print("[dim]✓ Conversation history cleared.[/dim]")
                continue



            if user_input.lower().startswith("/persona"):
                parts = user_input.split()
                if len(parts) < 2:
                    console.print("[yellow]Usage: /persona <coder|debugger|default>[/yellow]")
                    continue
                new_persona = parts[1].lower()
                if new_persona not in ("coder", "debugger", "default"):
                    console.print(f"[red]Unknown persona '{new_persona}'. Choose: coder, debugger, default[/red]")
                    continue
                try:
                    if agent is None:
                        agent = Agent(persona=new_persona, stream=True)
                    else:
                        agent.set_persona(new_persona)
                    current_persona = new_persona
                    auto_mode = False
                    color = _persona_color(new_persona)
                    console.print(f"[{color}]✓ Switched to persona: {new_persona.upper()}[/{color}]")
                except Exception as e:
                    console.print(f"[red]Failed to switch persona: {e}[/red]")
                continue

            # ── Auto-routing: pick a persona for every message ────
            if auto_mode:
                with Live(
                    Spinner("dots2", text=" [dim]Routing...[/dim]"),
                    refresh_per_second=10,
                    transient=True,
                ):
                    with ctrl_c_interrupts():
                        routed, route_method = wait_for(lambda: route_persona(user_input))
                if agent is None or routed != current_persona:
                    color = _persona_color(routed)
                    method_badge = (
                        "[dim cyan][llm][/dim cyan]"          if route_method == "llm"
                        else "[dim yellow][cache][/dim yellow]" if route_method == "cache"
                        else "[dim red][fallback][/dim red]"
                    )
                    console.print(
                        f"[dim]→ [{color}]{routed.upper()}[/{color}] persona  {method_badge}[/dim]"
                    )
                current_persona = routed
                if agent is not None:
                    agent.set_persona(current_persona)

            if agent is None:
                try:
                    agent = Agent(persona=current_persona, stream=True)
                except Exception as e:
                    console.print(f"[bold red]Initialization Error:[/bold red] {e}")
                    console.print(
                        f"[dim]Ouro reads its settings from {ENV_FILE}[/dim]"
                    )
                    continue

            # ── Agent Chat ───────────────────────────────────────────
            console.print("")
            run_request(agent, user_input, _persona_color(current_persona))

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
            "  ouro -C ..\\other-repo --persona coder\n"
            "  ouro --continue                   # go on with the last conversation here\n"
            "  ouro -p \"explain this project\"   # do one task and quit\n"
            "  ouro -p \"fix the tests\" --yes    # the same, without asking for approval\n"
            "\n"
            "Personas:\n"
            "  --persona auto     # routes per message (default)\n"
            "  --persona coder    # always coder\n"
            "  --persona debugger # always debugger\n"
            "  --persona default  # always default\n"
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
        "--persona",
        choices=["auto", "coder", "debugger", "default"],
        default="auto",
        help="Agent persona (default: auto — routes per message)",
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
    parser.add_argument("--version", action="version", version=f"ouro {__version__}")
    args = parser.parse_args()
    if args.yes and args.prompt is None:
        parser.error("--yes only works together with -p")
    if args.prompt is not None and not args.prompt.strip():
        parser.error("-p needs a task")
    return args


def main_sync():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    if args.prompt is not None:
        sys.exit(run_once(args.prompt, args.persona, allow_all=args.yes, resume=args.resume))
    asyncio.run(main_loop(persona=args.persona, resume=args.resume))

if __name__ == "__main__":
    main_sync()
