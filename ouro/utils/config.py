"""
Central configuration and shared dataclasses for Ouro.

Kept separate from main.py so that agents/worker.py and tools/spawn_agent.py
can import Config and AgentEvent without creating circular imports.
"""
import os
from dataclasses import dataclass
from typing import Any, Optional, Dict, List
from dotenv import load_dotenv

from ouro.utils.paths import DATA, ENV_FILE

load_dotenv(ENV_FILE)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _env_list(name: str) -> frozenset:
    return frozenset(x.strip() for x in os.getenv(name, "").split(",") if x.strip())


OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_OPENROUTER_MODEL = "deepseek/deepseek-v4.1-flash"
NVIDIA_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_NVIDIA_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"


def resolve_backend(env=None):
    """
    Work out (base_url, api_key, model_id) from environment variables.

    - If NVIDIA_API_KEY is set, Ouro uses NVIDIA's free API with NVIDIA_MODEL,
      else the default. Settings for other providers are ignored.
    - Otherwise, if OPENROUTER_API_KEY is set, Ouro uses OpenRouter. The model is
      OPENROUTER_MODEL, else MODEL_ID if it is an OpenRouter id (they contain
      a '/'), else the default. A leftover OPENAI_BASE_URL is ignored.
    - Otherwise, if OPENAI_BASE_URL is set, Ouro uses that OpenAI-compatible
      endpoint (e.g. a local model server) with OPENAI_API_KEY and MODEL_ID.
    - Otherwise there is no key, and Ouro asks for one.
    """
    env = os.environ if env is None else env

    def get(name):
        return (env.get(name) or "").strip()

    if get("NVIDIA_API_KEY"):
        return NVIDIA_BASE_URL, get("NVIDIA_API_KEY"), get("NVIDIA_MODEL") or DEFAULT_NVIDIA_MODEL

    if get("OPENROUTER_API_KEY") or not get("OPENAI_BASE_URL"):
        model_id = get("MODEL_ID")
        model = get("OPENROUTER_MODEL") or (model_id if "/" in model_id else "") or DEFAULT_OPENROUTER_MODEL
        return OPENROUTER_BASE_URL, get("OPENROUTER_API_KEY"), model

    return get("OPENAI_BASE_URL"), get("OPENAI_API_KEY"), get("MODEL_ID") or DEFAULT_OPENROUTER_MODEL


_BASE_URL, _API_KEY, _MODEL_ID = resolve_backend()


def _env_order(name: str) -> tuple:
    return tuple(x.strip() for x in os.getenv(name, "").split(",") if x.strip())


@dataclass(frozen=True)
class Config:
    # ── Inference Backend ──────────────────────────────────────────
    # NVIDIA: free, about 40 requests a minute.
    # OpenRouter: one key, hundreds of models, cost reported on every response.
    # A custom OpenAI-compatible endpoint also works; see resolve_backend() above.
    OPENAI_BASE_URL: str   = _BASE_URL
    OPENAI_API_KEY: str    = _API_KEY
    MODEL_ID: str          = _MODEL_ID
    IS_OPENROUTER: bool    = "openrouter.ai" in _BASE_URL
    IS_NVIDIA: bool        = "api.nvidia.com" in _BASE_URL
    # OpenRouter only: comma-separated hosts to use, in order, e.g. "deepinfra,together".
    # When set, OpenRouter won't fall back to other hosts, so every call runs the
    # same model build. Useful for fair comparisons.
    PROVIDER_ORDER: tuple  = _env_order("OURO_PROVIDER_ORDER")

    PERSONA: str           = "coder"
    # Every limit below can be set in .env, so it can match the model in use.
    MODEL_CONTEXT_LIMIT: int = _env_int("OURO_CONTEXT_LIMIT", 64_000)   # model's context window, in tokens
    MAX_OUTPUT_TOKENS: int   = _env_int("OURO_MAX_OUTPUT_TOKENS", 8_192)
    TEMPERATURE: float       = _env_float("OURO_TEMPERATURE", 0.1)
    MAX_RETRIES: int         = 3
    RETRY_DELAY: int         = 2

    # ── Agentic Loop ───────────────────────────────────────────────
    MAX_AGENTIC_TURNS: int  = _env_int("OURO_MAX_TURNS", 60)          # model calls per request
    WORKER_MAX_TURNS: int   = _env_int("OURO_WORKER_MAX_TURNS", 30)   # same, for spawned workers
    MAX_PARALLEL_TOOLS: int = 4    # max concurrent tool executions

    # ── Tools ──────────────────────────────────────────────────────
    # Longest tool output the model sees; longer output keeps its start and end.
    MAX_TOOL_OUTPUT_CHARS: int = _env_int("OURO_MAX_TOOL_OUTPUT", 12_000)
    BASH_TIMEOUT_MS: int       = _env_int("OURO_BASH_TIMEOUT_MS", 120_000)
    # Comma-separated tool names to hide from the model, e.g. "web_search,fetch_url".
    DISABLED_TOOLS: frozenset  = _env_list("OURO_DISABLED_TOOLS")

    # ── Run logs ───────────────────────────────────────────────────
    # One JSONL file per session with every model call and tool call.
    # Set OURO_RUN_LOG_DIR=off to turn logging off.
    RUN_LOG_DIR: str = os.getenv("OURO_RUN_LOG_DIR", str(DATA / "runs"))

    # ── Saved conversations ────────────────────────────────────────
    # The last conversation of each project, for `ouro --continue`.
    # Set OURO_SESSION_DIR=off to save nothing.
    SESSION_DIR: str = os.getenv("OURO_SESSION_DIR", str(DATA / "sessions"))




@dataclass
class AgentEvent:
    """
    Structured event payload yielded by Agent.chat() and consumed by the CLI.

    Types:
        text        — the next piece of a reply, as it arrives (streaming only)
        text_reset  — forget the pieces so far; the reply is starting over
        tool_call   — agent is about to call a tool
        tool_result — tool has returned a result
        answer      — agent's final prose response (loop ends)
        error       — unrecoverable failure (loop ends)
        info        — informational message (progress, routing, etc.)
        question    — agent needs user input (via question_tool)
    """
    type: str
    content: Any
    tool_name: Optional[str] = None
    tool_id: Optional[str]   = None
    tool_args: Optional[Dict] = None
    answers: Optional[List]  = None   # populated by CLI after question events
