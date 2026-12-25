import json

from ouro.utils.schema_helper import tool


@tool
def spawn_agent(task: str, agent_type: str = "explore", context: str = "") -> str:
    """
    Starts a subagent for a self-contained part of the work. It has its own
    conversation, so its tool calls don't fill yours; only its final answer comes back.

    TYPES:
    - explore: searches and reads, never changes anything. Use it to find where
      something is handled, how a part of the code works, or which files a change
      would touch, when that takes many searches.
    - general: can also edit files and run commands. Use it for an independent
      side task, such as writing tests for a module that is already done.
    - Any others that your instructions list under MORE SUBAGENTS.

    RULES:
    1. The subagent starts with no memory of this conversation. Put everything it
       needs in task and context, and say exactly what it should report back.
    2. Several explore agents can run at once: call spawn_agent several times in one step.
    3. Don't use it for a single search or read; call that tool yourself.

    :param task: A clear, self-contained description of the task and what to report back.
    :param agent_type: 'explore' (read-only, the default), 'general' (can change files) or a listed one.
    :param context: Background it needs: file names, earlier findings, constraints.
    """
    result = {"status": "failed", "task": task, "agent_type": agent_type, "answer": "",
              "tool_calls_made": 0, "error": None, "output": ""}

    def fail(message: str) -> str:
        result["error"] = result["output"] = message
        return json.dumps(result)

    if not task or not task.strip():
        return fail("'task' cannot be empty.")
    # Imported here: the tool registry loads this module while ouro.agents is still loading.
    from ouro.agents.worker import WorkerAgent, types
    if agent_type not in types():
        return fail(f"Unknown agent_type {agent_type!r}. Choose: {', '.join(types())}.")

    try:
        worker = WorkerAgent(agent_type=agent_type)
        tool_calls, answer, error = 0, "", ""
        for event in worker.chat(task.strip(), context=context):
            if event.type == "tool_call":
                tool_calls += 1
            elif event.type == "answer":
                answer = event.content
            elif event.type == "error":
                error = event.content
    except Exception as e:
        return fail(f"The {agent_type} agent crashed: {e}")

    if error and not answer:
        return fail(f"The {agent_type} agent failed: {error}")
    result.update(status="success", answer=answer, tool_calls_made=tool_calls,
                  output=f"The {agent_type} agent finished after {tool_calls} tool call(s).\n\nITS ANSWER:\n{answer}")
    return json.dumps(result)
