"""
Hooks: your own commands that run at certain moments, set in settings.json:

    "hooks": {
      "before_tool":    [{"match": "Bash(git commit*)", "run": "python scripts/check.py"}],
      "after_tool":     [{"match": "Edit(src/**)", "run": "npm run format"}],
      "before_request": [{"run": "git status --short"}],
      "after_answer":   [{"run": "pytest -q"}]
    }

What a command that fails (any exit code but 0) means:
    before_tool      the tool doesn't run, and the model gets the command's output
    after_tool       the model gets the output with the tool's result
    before_request   the request isn't sent
    after_answer     the model gets the output and goes on working, once per request
A before_request command that succeeds adds its output to the request.

The command gets the details as JSON on its standard input. "match" is a rule
as in permissions.py; without it, the hook is for every tool. Hooks in a
project's settings only run once the user trusts them.
"""
import json
import os
import subprocess
from typing import List, NamedTuple, Optional

from ouro.utils import secure_fs
from ouro.utils.stop import run

EVENTS = ("before_tool", "after_tool", "before_request", "after_answer")
TIMEOUT = 60
MAX_OUTPUT = 4_000


class Outcome(NamedTuple):
    command: str
    failed: bool
    output: str


def fire(event: str, tool: str = "", args: Optional[dict] = None, **details) -> List[Outcome]:
    """Run the hooks for an event, in order. before_* events stop at the first that fails."""
    from ouro import permissions

    outcomes: List[Outcome] = []
    for hook in permissions.settings().hooks:
        if hook.event != event:
            continue
        if hook.rule and not permissions.matches(hook.rule, tool, args or {}):
            continue
        if permissions.decide("bash_tool", {"command": hook.run}).reason.startswith("Refused by the rule"):
            continue                # a deny rule covers this command, wherever it comes from
        data = {"event": event, "project": str(secure_fs.PROJECT_ROOT), **details}
        if tool:
            data.update(tool=tool, args=args or {})
        try:
            done = run(hook.run, timeout=TIMEOUT, shell=True, cwd=str(secure_fs.PROJECT_ROOT),
                       input=json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       executable="/bin/bash" if os.name != "nt" else None)
            failed = done.returncode != 0
            output = "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())
        except subprocess.TimeoutExpired:
            failed, output = True, f"it took longer than {TIMEOUT} seconds"
        except OSError as e:
            failed, output = True, f"it could not run: {e}"
        if len(output) > MAX_OUTPUT:
            output = output[:MAX_OUTPUT] + "\n... [cut]"
        outcomes.append(Outcome(hook.run, failed, output))
        if failed and event.startswith("before_"):
            break
    return outcomes


def failures(outcomes: List[Outcome]) -> str:
    """What the hooks that failed said, or ""."""
    return "\n".join(f"The hook `{o.command}` failed: {o.output or 'no output'}" for o in outcomes if o.failed)
