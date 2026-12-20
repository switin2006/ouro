"""
Multi-agent system for Ouro.

Components:
    core.py     — AgentCore: the agent loop shared by the main agent and workers
    router.py   — persona classifier (model call, with a keyword fallback)
    worker.py   — WorkerAgent: isolated agent that cannot spawn sub-agents
    __init__.py — exports

The orchestrator pattern is implemented in tools/spawn_agent.py,
which creates WorkerAgent instances on-demand.
"""

from .worker import WorkerAgent
from .router import route_persona

__all__ = ["WorkerAgent", "route_persona"]
