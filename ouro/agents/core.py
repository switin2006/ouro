"""
The agent loop shared by the main agent (main.Agent) and spawned workers
(agents.worker.WorkerAgent).

Each request runs this loop:
    1. Send the conversation and the tool list to the model.
    2. If it asks for tools, run them (in parallel when there are several),
       add plain-text results to the conversation, and go back to 1.
    3. If it replies with text, that is the answer.
    4. If the step limit is reached, ask the model for a progress summary
       instead of stopping silently.

Every model call and tool call is recorded in a run log, and token counts,
cost (when the provider reports it) and timings are totalled per request.
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from typing import Any, Dict, Generator, Optional

from ouro import tool_registry
from ouro.tool_registry import execute_tool_call, format_for_model
from ouro.utils.config import AgentEvent, Config
from ouro.utils.context import ContextManager
from ouro.utils.llm import extra_body, make_client
from ouro.utils.prompts import get_system_prompt
from ouro.utils.runlog import RunLog

STEP_LIMIT_NOTE = (
    "[Ouro] You have reached the step limit for this request. Do not call any more tools. "
    "Reply with a short summary: what you did, the current state of the work, and what is left to do."
)


# Sent when a reply has neither a tool call nor an answer. Not stored in memory.
CUT_OFF_NOTE = (
    "[Ouro] Your last reply hit the length limit before you called a tool or answered, so nothing happened. "
    "Think briefly, then call a tool or give your final answer. Write long files in smaller steps."
)
EMPTY_NOTE = "[Ouro] Your last reply was empty. Call a tool to continue, or give your final answer."
MAX_NUDGES = 3      # in a row


@dataclass
class Usage:
    """Totals for one request (or a whole session)."""
    model_calls: int = 0
    tool_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: Optional[float] = None    # only when the provider reports it
    seconds: float = 0.0

    def add(self, other: "Usage") -> None:
        self.model_calls += other.model_calls
        self.tool_calls += other.tool_calls
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.seconds += other.seconds
        if other.cost is not None:
            self.cost = (self.cost or 0.0) + other.cost


def _usage_numbers(response: Any):
    """(prompt_tokens, completion_tokens, cost) from a response, where available."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return 0, 0, None
    prompt = getattr(usage, "prompt_tokens", 0) or 0
    completion = getattr(usage, "completion_tokens", 0) or 0
    cost = getattr(usage, "cost", None)
    if cost is None:
        extra = getattr(usage, "model_extra", None) or {}
        cost = extra.get("cost")
    try:
        cost = float(cost) if cost is not None else None
    except (TypeError, ValueError):
        cost = None
    return prompt, completion, cost


class AgentCore:
    label = "agent"
    excluded_tools = frozenset()
    default_max_turns = Config.MAX_AGENTIC_TURNS

    def __init__(
        self,
        persona: Optional[str] = None,
        hf_token: Optional[str] = None,
        client: Any = None,
        max_turns: Optional[int] = None,
        log: bool = True,
    ):
        """
        Args:
            persona:   'coder' | 'debugger' | 'default'. Defaults to Config.PERSONA.
            hf_token:  Optional API key override.
            client:    Optional ready-made OpenAI-compatible client (used by tests).
            max_turns: Model calls allowed per request.
            log:       Write a run log (see Config.RUN_LOG_DIR).
        """
        self.persona = persona or Config.PERSONA

        self.client = client if client is not None else make_client(hf_token)

        self.system_prompt = get_system_prompt(self.persona)
        self.memory = ContextManager(
            system_prompt=self.system_prompt,
            model_limit=Config.MODEL_CONTEXT_LIMIT,
            max_output=Config.MAX_OUTPUT_TOKENS,
        )
        self.tools = tool_registry.get_agent_tool_schemas(exclude=self.excluded_tools, refresh=True)
        self.max_turns = max_turns or self.default_max_turns
        self.session_usage = Usage()
        self.runlog = RunLog.create(self.label) if log else RunLog.disabled()
        self.runlog.event(
            "session_start",
            agent=self.label,
            model=Config.MODEL_ID,
            endpoint=Config.OPENAI_BASE_URL,
            provider_order=list(Config.PROVIDER_ORDER),
            persona=self.persona,
            max_turns=self.max_turns,
            context_limit=Config.MODEL_CONTEXT_LIMIT,
            tools=[t["function"]["name"] for t in self.tools],
        )

    # ──────────────────────────────────────────────────────────────
    #  Persona
    # ──────────────────────────────────────────────────────────────

    def set_persona(self, persona: str) -> None:
        """Switch persona for the next request, keeping the conversation."""
        if persona == self.persona:
            return
        self.persona = persona
        self.system_prompt = get_system_prompt(persona)
        self.memory.set_system_prompt(self.system_prompt)
        self.runlog.event("persona", persona=persona)

    # ──────────────────────────────────────────────────────────────
    #  Model call
    # ──────────────────────────────────────────────────────────────

    def _call_llm_with_retry(self, messages=None, use_tools: bool = True) -> Any:
        """Model call with backoff. use_tools=False asks for a plain-text reply."""
        kwargs: Dict[str, Any] = dict(
            model=Config.MODEL_ID,
            messages=messages if messages is not None else self.memory.get_messages(),
            max_tokens=Config.MAX_OUTPUT_TOKENS,
            temperature=Config.TEMPERATURE,
        )
        if use_tools and self.tools:
            kwargs["tools"] = self.tools
            kwargs["tool_choice"] = "auto"
        if extra_body():
            kwargs["extra_body"] = extra_body()

        retries = 0
        last_err: Optional[Exception] = None
        while retries <= Config.MAX_RETRIES:
            try:
                return self.client.chat.completions.create(**kwargs)
            except Exception as e:
                last_err = e
                msg = str(e)
                # 401/403 won't get better with retries — fail fast with a clear hint
                if "401" in msg or "403" in msg or "Wrong API Key" in msg or "Invalid username" in msg:
                    raise RuntimeError(
                        f"Auth rejected by backend at {Config.OPENAI_BASE_URL} (401/403). "
                        "Check that the right API key is set in .env for this backend, "
                        "and that no stale system env var is overriding it. "
                        "Restart the CLI after editing .env. "
                        f"Raw error: {msg}"
                    )
                # The benchmark's proxy has already waited and retried.
                if "PROVIDER_UNAVAILABLE" in msg:
                    raise RuntimeError(f"The model provider stopped answering. {msg}")
                if "402" in msg or "payment_required" in msg:
                    raise RuntimeError(
                        f"The provider at {Config.OPENAI_BASE_URL} needs payment or credit for this key. "
                        f"Raw error: {msg}"
                    )
                # A missing model won't appear on retry either.
                if "model_not_found" in msg or "does not exist" in msg:
                    raise RuntimeError(
                        f"Model '{Config.MODEL_ID}' is not available at {Config.OPENAI_BASE_URL}. "
                        "Set MODEL_ID in .env to a model this key can use. "
                        f"Raw error: {msg}"
                    )
                retries += 1
                if retries > Config.MAX_RETRIES:
                    break
                time.sleep(Config.RETRY_DELAY * retries)
        raise RuntimeError(f"LLM call failed after {Config.MAX_RETRIES} retries: {last_err}")

    def _timed_call(self, usage: Usage, turn: int, **kwargs) -> Any:
        """Call the model, add tokens and cost to `usage`, and log the call."""
        start = time.time()
        response = self._call_llm_with_retry(**kwargs)
        elapsed = time.time() - start
        prompt, completion, cost = _usage_numbers(response)
        usage.model_calls += 1
        usage.prompt_tokens += prompt
        usage.completion_tokens += completion
        if cost is not None:
            usage.cost = (usage.cost or 0.0) + cost

        message = response.choices[0].message
        self.runlog.event(
            "model_call",
            turn=turn,
            seconds=round(elapsed, 3),
            prompt_tokens=prompt,
            completion_tokens=completion,
            cost=cost,
            finish_reason=getattr(response.choices[0], "finish_reason", None),
            content=message.content,
            tool_calls=[
                {"id": tc.id, "name": tc.function.name, "arguments": tc.function.arguments}
                for tc in (message.tool_calls or [])
            ],
        )
        return response

    # ──────────────────────────────────────────────────────────────
    #  Tools
    # ──────────────────────────────────────────────────────────────

    def _run_tool(self, tc: dict):
        start = time.time()
        if tc.get("bad_arguments"):
            return json.dumps({"status": "failed", "error": tc["bad_arguments"]}), 0.0
        raw = execute_tool_call(tc["name"], tc["args"])
        return raw, time.time() - start

    def _execute_parallel(self, tool_calls_data: list) -> dict:
        """
        Run tool calls, concurrently when there are several.

        Returns:
            Dict mapping call_id → (raw_result, seconds).
        """
        if len(tool_calls_data) == 1:
            tc = tool_calls_data[0]
            return {tc["call_id"]: self._run_tool(tc)}

        max_workers = min(len(tool_calls_data), Config.MAX_PARALLEL_TOOLS)
        results: dict = {}
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            future_to_id = {pool.submit(self._run_tool, tc): tc["call_id"] for tc in tool_calls_data}
            for future in as_completed(future_to_id):
                call_id = future_to_id[future]
                try:
                    results[call_id] = future.result()
                except Exception as e:
                    results[call_id] = (json.dumps({"status": "failed", "error": str(e)}), 0.0)
        return results

    # ──────────────────────────────────────────────────────────────
    #  Main loop
    # ──────────────────────────────────────────────────────────────

    def chat(self, user_input: str) -> Generator[AgentEvent, None, None]:
        """
        Process one request through the agent loop.

        Yields AgentEvent objects:
            tool_call   — before each tool runs
            tool_result — after each tool returns (raw JSON, for the UI)
            answer      — final reply (also used for the step-limit summary)
            error       — unrecoverable failure
            info        — notes such as reaching the step limit
            stats       — last event: a dict of totals for this request
        """
        usage = Usage()
        start = time.time()
        self.runlog.event("request", content=user_input)
        yield from self._run(user_input, usage)
        usage.seconds = time.time() - start
        self.session_usage.add(usage)
        self.runlog.event("request_done", **asdict(usage))
        yield AgentEvent(type="stats", content=asdict(usage))

    def _run(self, user_input: str, usage: Usage) -> Generator[AgentEvent, None, None]:
        self.memory.add_message("user", user_input)
        note = None     # a one-time reminder for the next call
        nudges = 0

        for turn in range(1, self.max_turns + 1):
            try:
                if note:
                    reminder = [{"role": "user", "content": note}]
                    response = self._timed_call(usage, turn, messages=self.memory.get_messages() + reminder)
                else:
                    response = self._timed_call(usage, turn)
            except Exception as e:
                self.runlog.event("error", message=str(e))
                yield AgentEvent(type="error", content=f"Critical LLM Failure: {e}")
                return

            message = response.choices[0].message

            if not message.tool_calls:
                answer = message.content or ""
                cut_off = getattr(response.choices[0], "finish_reason", None) == "length"
                if (cut_off or not answer.strip()) and nudges < MAX_NUDGES:
                    nudges += 1
                    note = CUT_OFF_NOTE if cut_off else EMPTY_NOTE
                    self.runlog.event("nudge", turn=turn, reason="cut off" if cut_off else "empty")
                    continue
                self.memory.add_message("assistant", answer)
                self.runlog.event("answer", content=answer)
                yield AgentEvent(type="answer", content=answer)
                return

            note, nudges = None, 0

            tool_calls_data = []
            for tc in message.tool_calls:
                data = {"call_id": tc.id, "name": tc.function.name, "args": {}}
                try:
                    data["args"] = json.loads(tc.function.arguments or "{}")
                    if not isinstance(data["args"], dict):
                        raise ValueError("expected a JSON object")
                except ValueError as e:
                    # Don't run the tool with missing arguments; tell the model instead.
                    data["args"] = {}
                    data["bad_arguments"] = (
                        f"The arguments were not valid JSON ({e}), so the tool did not run. Send the call again; "
                        "if the arguments were long, they may have been cut off, so use smaller steps."
                    )
                    tc.function.arguments = "{}"    # providers reject broken JSON in the history
                tool_calls_data.append(data)
            self.memory.add_tool_calls(message)

            for tc in tool_calls_data:
                yield AgentEvent(
                    type="tool_call",
                    content="Executing tool...",
                    tool_name=tc["name"],
                    tool_id=tc["call_id"],
                    tool_args=tc["args"],
                )

            # execute_tool_call asks for approval where needed.
            results = self._execute_parallel(tool_calls_data)
            usage.tool_calls += len(tool_calls_data)

            # Results go back in the original order, as the API requires.
            for tc in tool_calls_data:
                raw, seconds = results[tc["call_id"]]
                for_model = format_for_model(tc["name"], raw)
                self.runlog.event(
                    "tool_result",
                    turn=turn,
                    id=tc["call_id"],
                    name=tc["name"],
                    args=tc["args"],
                    seconds=round(seconds, 3),
                    raw_chars=len(str(raw)),
                    content=for_model,
                )
                yield AgentEvent(
                    type="tool_result",
                    content=raw,
                    tool_name=tc["name"],
                    tool_id=tc["call_id"],
                    tool_args=tc["args"],
                )
                self.memory.add_message("tool", for_model, tool_call_id=tc["call_id"])

        # ── Step limit: ask for a summary instead of stopping silently ──
        self.runlog.event("step_limit", max_turns=self.max_turns)
        yield AgentEvent(
            type="info",
            content=f"Reached the step limit ({self.max_turns}). Asking for a progress summary.",
        )
        note = {"role": "user", "content": STEP_LIMIT_NOTE}
        try:
            response = self._timed_call(
                usage, self.max_turns + 1,
                messages=self.memory.get_messages() + [note],
                use_tools=False,
            )
            summary = response.choices[0].message.content or "(no summary returned)"
        except Exception as e:
            self.runlog.event("error", message=str(e))
            yield AgentEvent(
                type="error",
                content=f"Reached the step limit ({self.max_turns}) and the summary request failed: {e}",
            )
            return
        self.memory.add_message("assistant", summary)
        self.runlog.event("answer", content=summary, step_limit=True)
        yield AgentEvent(
            type="answer",
            content=f"**Stopped at the step limit ({self.max_turns} steps).**\n\n{summary}",
        )

    # ──────────────────────────────────────────────────────────────
    #  Utilities
    # ──────────────────────────────────────────────────────────────

    def clear_memory(self) -> None:
        """Reset conversation history and re-scan tools from disk."""
        self.memory.clear()
        self.tools = tool_registry.get_agent_tool_schemas(exclude=self.excluded_tools, refresh=True)
        self.runlog.event("clear")
