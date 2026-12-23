"""
The agents of Ouro.

    core.py    AgentCore: the agent loop shared by the main agent and subagents
    worker.py  WorkerAgent: a subagent, of type 'general' or 'explore'

The main agent is ouro.main.Agent. Subagents are started by the spawn_agent
tool (tools/spawn_agent.py).
"""

from .worker import WorkerAgent

__all__ = ["WorkerAgent"]
