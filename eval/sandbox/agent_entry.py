"""
Runs inside the task container: start Ouro on one task and save what happened.

Tool calls are approved automatically here, so this refuses to run anywhere
but in a container started by the runner.

With OURO_TRIES=2 it reports after the first try and waits: the runner grades
the code and either ends the attempt or sends back the failed tests, and Ouro
continues in the same conversation.
"""
import json
import os
import sys
import time
import traceback

if os.environ.get("OURO_SANDBOX") != "1" or not os.path.exists("/.dockerenv"):
    sys.exit("agent_entry.py only runs inside an Ouro task container")

from ouro.main import Agent  # noqa: E402
from ouro.tool_registry import set_approver  # noqa: E402

set_approver(lambda name, args: True)


def save(path, data):
    """Write completely before the runner can see the file."""
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(path + ".part", path)


def one_try(agent, task):
    result = {"status": "crashed", "answer": "", "error": "", "stats": {}}
    step_limit = False
    try:
        for event in agent.chat(task):
            if event.type == "info" and "step limit" in str(event.content):
                step_limit = True
            elif event.type == "answer":
                result["status"] = "step_limit" if step_limit else "finished"
                result["answer"] = event.content
            elif event.type == "error":
                result["status"] = "step_limit" if step_limit else "error"
                result["error"] = str(event.content)
            elif event.type == "stats":
                result["stats"] = event.content
    except Exception:
        result["error"] = traceback.format_exc()
    return result


tries = int(os.environ.get("OURO_TRIES", "1"))
with open("/out/task.md", encoding="utf-8") as f:
    task = f.read()
try:
    agent = Agent(persona="coder")
except Exception:
    save("/out/result-1.json", {"status": "crashed", "answer": "", "error": traceback.format_exc(), "stats": {}})
    sys.exit(1)

for n in range(1, tries + 1):
    result = one_try(agent, task)
    save(f"/out/result-{n}.json", result)
    if n == tries or result["status"] in ("crashed", "error"):
        break
    while not os.path.exists(f"/out/reply-{n}.json"):
        time.sleep(0.3)
    with open(f"/out/reply-{n}.json", encoding="utf-8") as f:
        task = json.load(f)["message"]
    if not task:
        break
