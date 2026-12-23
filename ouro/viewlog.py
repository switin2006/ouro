"""
See what Ouro did: its messages, every tool call and what each one returned.

    ouro-logs                    list recent runs, newest first
    ouro-logs 1                  show number 1 from that list
    ouro-logs latest --follow    watch the newest run live (Ctrl+C to stop)
    ouro-logs baseline-v0-120b   show a benchmark run by name
    ouro-logs wordy              show attempts at one task

Options:
    --full      don't shorten long code and output
    --patch     also show the changes Ouro made (benchmark runs)
    --tests     also show the hidden tests' output (benchmark runs)

Covers normal Ouro sessions (runs/) and benchmark attempts (results/).
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from ouro.utils.config import Config
from ouro.utils.paths import DATA

RESULTS = DATA / "results"
SHORT_LINES, SHORT_CHARS = 15, 1500

console = Console()


def clean(value):
    """Logs hold text from a model and from commands; show control characters, don't run them."""
    return "".join(c if c.isprintable() or c in "\n\t" else repr(c)[1:-1]
                   for c in str(value).replace("\r\n", "\n"))


def shorten(value, full):
    value = clean(value)
    if full:
        return value
    lines = value.split("\n")
    short = "\n".join(lines[:SHORT_LINES])[:SHORT_CHARS]
    left_lines = len(lines) - short.count("\n") - 1
    if len(short) < len(value):
        short += f"\n... {f'{left_lines} more lines' if left_lines else 'more'} (use --full)"
    return short


def find_logs():
    """Every log as a dict, newest first."""
    found = []
    for path in RESULTS.glob("*/*/*/log/*.jsonl"):
        attempt = path.parent.parent
        found.append({"path": path, "kind": "benchmark", "run": attempt.parent.parent.name,
                      "task": attempt.parent.name, "attempt": attempt.name, "dir": attempt})
    sessions = Path(Config.RUN_LOG_DIR)
    if sessions.is_dir():
        for path in sessions.glob("*.jsonl"):
            found.append({"path": path, "kind": "session", "run": path.stem, "task": "", "attempt": "", "dir": None})
    return sorted(found, key=lambda x: x["path"].stat().st_mtime, reverse=True)


def outcome(log):
    """How a benchmark attempt was graded, or '' if it isn't graded yet."""
    file = RESULTS / log["run"] / "results.jsonl"
    if log["kind"] != "benchmark" or not file.exists():
        return ""
    result = ""
    for line in file.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["task"] == log["task"] and str(row["attempt"]) == log["attempt"]:
            result = row["outcome"]
    return result


def read_events(path, start=0):
    """Complete events from byte `start` on, and the position to continue from."""
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read()
    end = data.rfind(b"\n") + 1     # a line still being written waits for the next read
    events = []
    for line in data[:end].splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events, start + end


def print_list(logs, limit=20):
    table = Table(title="Recent Ouro runs", header_style="bold", title_style="bold cyan")
    table.add_column("#", justify="right")
    table.add_column("When")
    table.add_column("Run", overflow="fold")
    table.add_column("Request or task", overflow="fold")
    table.add_column("Steps", justify="right")
    table.add_column("Result")
    for n, log in enumerate(logs[:limit], 1):
        events, _ = read_events(log["path"])
        steps = sum(e["event"] == "model_call" for e in events)
        request = next((e["content"] for e in events if e["event"] == "request"), "")
        result = outcome(log)
        what = f"{log['task']} #{log['attempt']}" if log["task"] else clean(request).split("\n")[0][:60]
        table.add_row(str(n), datetime.fromtimestamp(log["path"].stat().st_mtime).strftime("%d %b %H:%M"),
                      Text(log["run"]), Text(what), str(steps),
                      Text(result, style="green" if result == "solved" else "yellow"))
    console.print(table)
    console.print("[dim]Show one: ouro-logs 1     Watch live: ouro-logs latest --follow[/dim]")


def show_call(call, full):
    """One tool call with its arguments, long values on their own lines."""
    try:
        args = json.loads(call["arguments"] or "{}")
    except ValueError:
        args = {"arguments": call["arguments"]}
    if not isinstance(args, dict):
        args = {"arguments": args}
    line = Text("  ▶ ", style="bold yellow") + Text(clean(call["name"]), style="bold yellow")
    blocks = []
    for key, value in args.items():
        value = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if "\n" in value or len(value) > 100:
            blocks.append((key, value))
        else:
            line += Text(f"  {key}=", style="dim") + Text(clean(value), style="cyan")
    console.print(line)
    for key, value in blocks:
        console.print(Text(f"    {key}:", style="dim"))
        console.print(Text(shorten(value, full), style="cyan"), soft_wrap=False)


def show_event(e, full):
    kind = e["event"]
    if kind == "session_start":
        console.print(Text(f"model {e.get('model')} · {e.get('role') or e.get('persona')} agent · step limit {e.get('max_turns')}",
                           style="dim"))
    elif kind == "request":
        console.print(Panel(Text(shorten(e["content"], full)), title="Request", border_style="blue"))
    elif kind == "model_call":
        info = f"Step {e['turn']} · {e['seconds']:.1f}s · {e['prompt_tokens']:,} in / {e['completion_tokens']:,} out"
        if e.get("cost"):
            info += f" · ${e['cost']:.4f}"
        console.print(Rule(Text(info, style="dim"), align="left", style="dim"))
        if e.get("content") and e.get("tool_calls"):
            console.print(Text(shorten(e["content"], full)))
        for call in e.get("tool_calls") or []:
            show_call(call, full)
    elif kind == "tool_result":
        console.print(Text(f"  ◀ {clean(e['name'])} ({e['seconds']:.1f}s)", style="green"))
        console.print(Text(shorten(e["content"], full), style="dim"))
    elif kind == "answer":
        console.print(Panel(Text(clean(e["content"]) or "(empty)"), title="Final answer", border_style="green"))
    elif kind == "step_limit":
        console.print(Text(f"Reached the step limit ({e.get('max_turns')})", style="bold red"))
    elif kind == "error":
        console.print(Panel(Text(clean(e.get("message", ""))), title="Error", border_style="red"))
    elif kind == "nudge":
        console.print(Text(f"  Reply was {e.get('reason')}; asked the model to continue", style="yellow"))
    elif kind == "stopped":
        console.print(Text("Stopped by the user", style="bold yellow"))
    elif kind == "persona":
        console.print(Text(f"persona changed to {e.get('persona')}", style="dim"))
    elif kind == "request_done":
        cost = f" · ${e['cost']:.4f}" if e.get("cost") else ""
        console.print(Text(f"Done: {e['model_calls']} model calls · {e['tool_calls']} tool calls · "
                           f"{e['prompt_tokens'] + e['completion_tokens']:,} tokens{cost} · {e['seconds']:.0f}s",
                           style="bold"))


def show(log, args):
    name = f"{log['run']}  {log['task']} #{log['attempt']}" if log["task"] else log["run"]
    console.print(Rule(Text(name, style="bold cyan"), style="cyan"))
    events, position = read_events(log["path"])
    for e in events:
        show_event(e, args.full)
    if args.follow:
        follow(log, position, events, args.full)
    if log["dir"]:
        result = outcome(log)
        console.print(Text(f"Graded: {result or 'not graded yet'}",
                           style="bold green" if result == "solved" else "bold yellow"))
        for wanted, file, lexer in ((args.patch, "patch.diff", "diff"), (args.tests, "test_output.txt", "text")):
            if not wanted:
                continue
            path = log["dir"] / file
            body = clean(path.read_text(encoding="utf-8", errors="replace")) if path.exists() else ""
            console.print(Panel(Syntax(body, lexer, word_wrap=True) if body.strip() else Text("(nothing)"), title=file))


def follow(log, position, events, full):
    """Print new events as they are written, until the attempt or the user ends it."""
    def ended(new):
        return log["kind"] == "benchmark" and any(e["event"] == "request_done" for e in new)

    if ended(events):
        return
    console.print(Text("watching for more... (Ctrl+C to stop)", style="dim"))
    while True:
        new, position = read_events(log["path"], position)
        for e in new:
            show_event(e, full)
        if ended(new):
            return
        time.sleep(1)


def select(logs, what):
    """The logs meant by a number, 'latest', a run name or a task name."""
    if what == "latest":
        return logs[:1]
    if what.isdigit() and 1 <= int(what) <= len(logs):
        return [logs[int(what) - 1]]
    exact = [x for x in logs if what in (x["run"], x["task"])]
    return exact or [x for x in logs if what in x["run"]]


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="ouro-logs", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", nargs="?", help="a number from the list, 'latest', a run name or a task name")
    parser.add_argument("--follow", "-f", action="store_true", help="keep showing new steps as they happen")
    parser.add_argument("--full", action="store_true", help="don't shorten long code and output")
    parser.add_argument("--patch", action="store_true", help="show the changes Ouro made")
    parser.add_argument("--tests", action="store_true", help="show the hidden tests' output")
    args = parser.parse_args()

    logs = find_logs()
    if not logs:
        console.print("No logs yet. Use Ouro first, then come back.")
        return 1
    if not args.what:
        print_list(logs)
        return 0
    chosen = select(logs, args.what)
    if not chosen:
        console.print(Text(f"Nothing matches '{args.what}'. Run ouro-logs to see the list."))
        return 1
    if args.follow:
        chosen = chosen[:1]
    try:
        for log in reversed(chosen):     # oldest first, so the newest ends up at the bottom
            show(log, args)
    except KeyboardInterrupt:
        console.print("\n[dim]stopped watching[/dim]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
