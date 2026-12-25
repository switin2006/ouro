import json

from ouro import permissions, tool_registry
from ouro.utils import plans
from ouro.utils.schema_helper import tool


@tool
def exit_plan_mode(plan: str) -> str:
    """
    Shows your plan to the user and asks whether to carry it out. Only offered
    in plan mode. Call it once you have explored enough to know what to change.

    Write the plan in Markdown: the steps in order, the files each one changes,
    and how you'll check that it works. Be concrete; leave out what you won't do.

    If the user accepts, plan mode ends and you carry out the plan in the same
    request. If not, you get their feedback and stay in plan mode.

    :param plan: The plan, in Markdown.
    """
    def result(status: str, output: str, **extra) -> str:
        return json.dumps({"status": status, "output": output, **extra})

    if permissions.mode() != "plan":
        return result("failed", "Plan mode is not on. Go ahead with the work.")
    if not str(plan).strip():
        return result("failed", "The plan is empty. Write the steps, the files they change and how you'll check them.")
    path = plans.save(plan)
    answer = tool_registry.ask_about_plan(plan)
    if answer is None:
        return result("failed", "Nobody can approve a plan here. Give the plan as your final answer, and change nothing.")
    new_mode, feedback = answer
    edited = plans.read(path)           # the user can change the file before answering
    changed = bool(edited) and edited != plan.strip()
    if changed:
        plan = edited
    version = f"\n\nThe user edited the plan. This is their version:\n{plan}" if changed else ""
    if new_mode == "plan":
        return result("rejected", "The user doesn't want this plan yet. Stay in plan mode and revise it."
                      + (f" Their feedback: {feedback}" if feedback else "") + version, plan=plan)
    plans.accept(plan)
    permissions.set_mode(new_mode)
    how = ("File changes go through without asking; commands still ask." if new_mode == "accept-edits"
           else "The user approves each change.")
    return result("success", f"The user approved the plan, and plan mode is off. {how} Carry out the plan now; "
                  "for several steps, keep a to-do list with todo_write." + version, plan=plan, mode=new_mode)
