"""
The main Ouro agent.

The agent loop itself lives in agents/core.py and is shared with the
workers that spawn_agent creates; this class is the top-level agent the
CLI talks to. It can use every tool, including spawn_agent.
"""
from ouro.agents.core import AgentCore, Usage
from ouro.utils import file_state, plans, todos

# Config and AgentEvent live in utils/config.py so other modules can import
# them without creating circular imports through main.py.
from ouro.utils.config import AgentEvent, Config

# Re-export so cli.py can do: from main import Agent, AgentEvent, Config
__all__ = ["Agent", "AgentEvent", "Config", "Usage"]


class Agent(AgentCore):
    """Main orchestrator agent: any OpenAI-compatible chat model with native tool calling."""

    label = "main"
    role = "main"
    default_max_turns = Config.MAX_AGENTIC_TURNS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._new_conversation()

    def clear_memory(self) -> None:
        super().clear_memory()
        self._new_conversation()

    @staticmethod
    def _new_conversation() -> None:
        """Nothing has been read and nothing is planned yet."""
        file_state.forget()
        todos.clear()
        plans.clear()
