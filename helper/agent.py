"""
Runs inside the sealed container: let Ouro work on one issue and save the result.

Tool calls are approved automatically here, so this refuses to run anywhere
but in a container started by fix.py.
"""
import json
import os
import sys
import traceback

if os.environ.get("OURO_SANDBOX") != "1" or not os.path.exists("/.dockerenv"):
    sys.exit("agent.py only runs inside a container started by fix.py")

from ouro.agents.router import route_persona  # noqa: E402
from ouro.main import Agent  # noqa: E402
from ouro.tool_registry import set_approver  # noqa: E402
from ouro.utils import proof  # noqa: E402

TASK, RESULT = "/ouro-task.md", "/ouro-result.json"


def main():
    result = {"status": "crashed", "answer": "", "error": "", "stats": {}, "proof": None}
    try:
        with open(TASK, encoding="utf-8") as f:
            task = f.read()
        set_approver(lambda name, args: True)
        persona, _ = route_persona(task)
        agent = Agent(persona="debugger" if persona == "debugger" else "coder")
        for event in agent.chat(task):
            if event.type == "tool_call":
                print(event.tool_name, " ".join(str(event.tool_args).split())[:150], flush=True)
            elif event.type == "answer":
                result.update(status="finished", answer=event.content)
            elif event.type == "error":
                result.update(status="error", error=str(event.content))
            elif event.type == "stats":
                result["stats"] = event.content
        done = proof.current
        if done.done:
            result["proof"] = {"command": done.command, "tests": list(done.tests)}
    except Exception:
        result["error"] = traceback.format_exc()
    with open(RESULT, "w", encoding="utf-8") as f:
        json.dump(result, f)


main()
