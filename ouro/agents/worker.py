"""
WorkerAgent: a subagent started by the spawn_agent tool.

It runs the same loop as the main agent (agents/core.py), with its own
conversation and step limit (Config.WORKER_MAX_TURNS). There are two types:

  general  can do what the main agent does, except start further subagents
           (no endless chains), prove fixes (a request has one proof, and the
           main agent owns it), write the to-do list (that is the user's view
           of the main agent's work) or save notes.
  explore  can only search and read. It is quick and safe, and keeps a long
           search out of the main agent's context.

Users can define more in .ouro/agents (see utils/extend.py). Each is one of
these two types with instructions of its own.
"""
from typing import Generator

from ouro import tool_registry
from ouro.agents.core import AgentCore
from ouro.utils import extend
from ouro.utils.config import AgentEvent, Config

TYPES = ("general", "explore")
NOT_FOR_WORKERS = frozenset({"spawn_agent", "prove_fix", "todo_write", "exit_plan_mode", "remember"})
READ_ONLY = frozenset({"repo_map", "read_file", "grep_tool", "glob_tool", "list_files", "web_search", "fetch_url"})


def types() -> list:
    """The two types and the user's own subagents."""
    return [*TYPES, *(name for name in extend.find("agents")[0] if name not in TYPES)]


def _excluded(agent_type: str) -> frozenset:
    if agent_type == "general":
        return NOT_FOR_WORKERS
    names = {s["function"]["name"] for s in tool_registry.get_all_tool_schemas()}
    return frozenset(names - READ_ONLY)


class WorkerAgent(AgentCore):
    label = "worker"
    default_max_turns = Config.WORKER_MAX_TURNS

    def __init__(self, agent_type: str = "general", **kwargs):
        if agent_type not in TYPES:
            custom = extend.find("agents")[0].get(agent_type)
            if custom is None:
                raise ValueError(f"unknown agent type {agent_type!r}; choose one of: {', '.join(types())}")
            self.instructions = custom.text
            agent_type = custom.settings.get("type", "explore")
        self.role = agent_type
        self.excluded_tools = _excluded(agent_type)
        self.uses_servers = agent_type == "general"
        super().__init__(**kwargs)

    def chat(self, user_input: str, context: str = "") -> Generator[AgentEvent, None, None]:
        """Run one task. `context` is added as a note from the main agent first."""
        if context:
            self.memory.add_message("system", f"[CONTEXT FROM THE MAIN AGENT]\n{context}")
        yield from super().chat(user_input)
