"""
WorkerAgent — an isolated agent used by the spawn_agent tool.

It runs the same loop as the main agent (agents/core.py), with three
differences:
  1. It cannot call spawn_agent (no recursive spawning) or prove_fix (a request
     has one proof, and the main agent owns it).
  2. It has its own step limit (Config.WORKER_MAX_TURNS).
  3. It can take context from the orchestrator, added before the task.
"""
from typing import Generator

from ouro.agents.core import AgentCore
from ouro.utils.config import AgentEvent, Config


class WorkerAgent(AgentCore):
    label = "worker"
    excluded_tools = frozenset({"spawn_agent", "prove_fix"})
    default_max_turns = Config.WORKER_MAX_TURNS

    def chat(self, user_input: str, context: str = "") -> Generator[AgentEvent, None, None]:
        """Run one task. `context` is added as a note from the orchestrator first."""
        if context:
            self.memory.add_message("system", f"[CONTEXT FROM ORCHESTRATOR]\n{context}")
        yield from super().chat(user_input)
