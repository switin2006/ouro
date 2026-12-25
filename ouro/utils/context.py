"""
Conversation memory with token budgeting.

History is trimmed in whole blocks so the API never sees a broken sequence:
an assistant message that made tool calls is always kept or dropped together
with all of its tool results. The latest user request is always kept, so the
model never loses sight of what it was asked to do.

When the window fills up, older steps are first shortened: their tool
results are replaced by a one-line note and long tool arguments are cut.
The model still sees which actions it took, just not their full output.
Only if that is not enough are the oldest steps dropped.

Before it comes to that, the agent has the older part summarized (see
compact() in agents/core.py). The full history stays in `messages`; `summary`
stands in for the first `summarized` of them when the model is called. So
/rewind can still go back to any message, and a failed summary loses nothing.
"""
import json
from typing import Any, Dict, List, Optional

# Hard cap on a single tool result. Anything bigger is cut, so one huge
# file read can't push the rest of the conversation out of the window.
MAX_TOOL_RESULT_CHARS = 24_000

COMPACT_AT = 0.8        # summarize when the conversation fills this share of the window
KEEP_RECENT = 0.3       # and keep this share of it word for word
WORTH_IT = 0.15         # unless there is less than this share to summarize
SUMMARY_TOOL_CHARS = 1_500      # of each tool result, for the model that summarizes

SUMMARY_NOTE = "[Ouro] The earlier part of our conversation was summarized to save space:\n\n"
SUMMARY_REPLY = "Understood. I'll continue from there, and read files again when I need their exact content."

# In a shortened step, tool-call arguments longer than this are cut.
MASKED_ARG_CHARS = 300


def _assistant_dict(message: Any) -> Dict[str, Any]:
    """Convert an SDK assistant message (or a dict) into a plain API dict."""
    if isinstance(message, dict):
        return message

    tool_calls = [
        {
            "id": tc.id,
            "type": "function",
            "function": {
                "name": tc.function.name,
                "arguments": tc.function.arguments or "{}",
            },
        }
        for tc in (message.tool_calls or [])
    ]
    msg: Dict[str, Any] = {"role": "assistant", "content": message.content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return msg


def _shorten_args(arguments: str) -> str:
    """Cut long string values in a JSON arguments string, keeping it valid JSON."""
    if len(arguments) <= MASKED_ARG_CHARS:
        return arguments
    try:
        data = json.loads(arguments)
    except (TypeError, ValueError):
        return json.dumps({"note": f"arguments hidden ({len(arguments)} chars)"})
    if isinstance(data, dict):
        data = {
            k: (v[:MASKED_ARG_CHARS] + f"... [{len(v)} chars]" if isinstance(v, str) and len(v) > MASKED_ARG_CHARS else v)
            for k, v in data.items()
        }
    return json.dumps(data, ensure_ascii=False)


class ContextManager:
    def __init__(self, system_prompt: Dict[str, str], model_limit: int = 131072, max_output: int = 8192):
        """
        Args:
            system_prompt: The system message.
            model_limit: Hard limit of the model, in tokens.
            max_output: Tokens reserved for the reply.
        """
        self.system_prompt = system_prompt
        # History budget: (model limit - output reserve) minus a 5% safety buffer
        self.safe_token_limit = int((model_limit - max_output) * 0.95)
        self.max_tool_chars = min(MAX_TOOL_RESULT_CHARS, max(1_000, self.safe_token_limit * 2))
        self.messages: List[Dict[str, Any]] = [system_prompt]
        self.summary = ""
        self.summarized = 0     # how many messages after the system prompt the summary covers
        self.last_prompt = 0    # tokens of the last call as the provider counted them; 0 if unknown

    # ── Adding messages ────────────────────────────────────────────

    def add_message(self, role: str, content: str, tool_call_id: Optional[str] = None):
        content = str(content)
        if role == "tool" and len(content) > self.max_tool_chars:
            content = (
                content[: self.max_tool_chars]
                + f"\n...[tool result truncated: {len(content)} chars total]"
            )
        msg: Dict[str, Any] = {"role": role, "content": content}
        if tool_call_id:
            msg["tool_call_id"] = tool_call_id
        self.messages.append(msg)

    def add_tool_calls(self, message_object: Any):
        self.messages.append(_assistant_dict(message_object))

    def finish_stopped_request(self):
        """
        Make the history valid after a request was stopped half-way.

        The API requires a result for every tool call, and a reply after
        every request.
        """
        last = next((i for i in range(len(self.messages) - 1, -1, -1) if self.messages[i].get("role") != "tool"), 0)
        done = {m.get("tool_call_id") for m in self.messages[last + 1:]}
        for tc in self.messages[last].get("tool_calls") or []:
            if tc["id"] not in done:
                self.add_message("tool", "Stopped by the user. It may have been partly done.", tool_call_id=tc["id"])
        if self.messages[-1].get("role") in ("user", "tool"):
            self.add_message("assistant", "(The user stopped me here.)")

    # ── Budgeting ──────────────────────────────────────────────────

    def _estimate_tokens(self, msg: Any) -> int:
        """Rough estimate: ~4 characters per token, including tool-call arguments."""
        if isinstance(msg, dict):
            text = json.dumps(msg, ensure_ascii=False, default=str)
        else:
            text = str(msg)
        return len(text) // 4 + 4

    def _blocks(self, history: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
        """Group history so tool results stay with the assistant message that requested them."""
        blocks: List[List[Dict[str, Any]]] = []
        for msg in history:
            if msg.get("role") == "tool" and blocks and (
                blocks[-1][0].get("tool_calls") or blocks[-1][0].get("role") == "tool"
            ):
                blocks[-1].append(msg)
            else:
                blocks.append([msg])
        return blocks

    def _mask_block(self, block: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """A shortened copy of a step: tool results become a note, long arguments are cut."""
        names = {}
        masked: List[Dict[str, Any]] = []
        for msg in block:
            if msg.get("tool_calls"):
                calls = []
                for tc in msg["tool_calls"]:
                    fn = tc.get("function", {})
                    names[tc.get("id")] = fn.get("name", "tool")
                    calls.append({**tc, "function": {**fn, "arguments": _shorten_args(fn.get("arguments", "{}"))}})
                masked.append({**msg, "tool_calls": calls})
            elif msg.get("role") == "tool":
                name = names.get(msg.get("tool_call_id"), "tool")
                size = len(str(msg.get("content", "")))
                masked.append({**msg, "content": f"[Earlier {name} output hidden to save space ({size} chars). Run it again if you need it.]"})
            else:
                masked.append(msg)
        return masked

    def get_messages(self) -> List[Dict[str, Any]]:
        """
        Returns history that fits within the context window.

        Always kept: the system prompt, the latest user request (and any
        system notes just before it), and the newest block. Older blocks are
        added newest-first: in full while they fit, then shortened, then
        dropped once even the shortened form no longer fits.
        """
        history = self._visible()

        # The current request: the last user message, plus any system notes
        # (e.g. orchestrator context for workers) that directly precede it.
        last_user = max((i for i, m in enumerate(history) if m.get("role") == "user"), default=None)
        if last_user is None:
            pinned_start = len(history)
        else:
            pinned_start = last_user
            while pinned_start > 0 and history[pinned_start - 1].get("role") == "system":
                pinned_start -= 1
        pinned = history[pinned_start:last_user + 1] if last_user is not None else []
        after = history[last_user + 1:] if last_user is not None else history

        budget = self.safe_token_limit
        budget -= self._estimate_tokens(self.system_prompt)
        budget -= sum(self._estimate_tokens(m) for m in pinned)
        intro = self._summary_messages()
        budget -= sum(self._estimate_tokens(m) for m in intro)

        # Work done since the request, newest first, in whole blocks.
        kept_after: List[Dict[str, Any]] = []
        kept_blocks = 0
        masking = False
        for i, block in enumerate(reversed(self._blocks(after))):
            cost = sum(self._estimate_tokens(m) for m in block)
            if i > 0 and (masking or cost > budget):
                masking = True   # from here on, older steps are shortened
                block = self._mask_block(block)
                cost = sum(self._estimate_tokens(m) for m in block)
                if cost > budget:
                    break
            budget -= cost       # the newest block is always kept, even if large
            kept_after = block + kept_after
            kept_blocks += 1
        dropped_after = masking or kept_blocks < len(self._blocks(after))

        # Earlier conversation, only if everything since the request fit.
        kept_before: List[Dict[str, Any]] = []
        if not dropped_after:
            for block in reversed(self._blocks(history[:pinned_start])):
                cost = sum(self._estimate_tokens(m) for m in block)
                if cost > budget:
                    break
                budget -= cost
                kept_before = block + kept_before

        return [self.system_prompt] + intro + kept_before + pinned + kept_after

    # ── Summarizing ────────────────────────────────────────────────

    def _summary_messages(self) -> List[Dict[str, Any]]:
        if not self.summary:
            return []
        return [{"role": "user", "content": SUMMARY_NOTE + self.summary},
                {"role": "assistant", "content": SUMMARY_REPLY}]

    @staticmethod
    def _request_span(history: List[Dict[str, Any]]) -> Optional[tuple]:
        """(start, end) of the latest user message with the system notes right before it."""
        last = max((i for i, m in enumerate(history) if m.get("role") == "user"), default=None)
        if last is None:
            return None
        start = last
        while start > 0 and history[start - 1].get("role") == "system":
            start -= 1
        return start, last + 1

    def _visible(self) -> List[Dict[str, Any]]:
        """The history that isn't summarized, plus the current request if the summary reaches past it."""
        history = self.messages[1:]
        rest = history[self.summarized:]
        span = self._request_span(history)
        if self.summarized and span and span[0] < self.summarized:
            return history[span[0]:span[1]] + rest
        return rest

    def used(self) -> int:
        """Roughly how many tokens the next call would send if nothing was shortened."""
        parts = [self.system_prompt, *self._summary_messages(), *self._visible()]
        return max(self.last_prompt, sum(self._estimate_tokens(m) for m in parts))

    def fill(self) -> float:
        """How full the window is, from 0 to 1."""
        return min(1.0, self.used() / max(1, self.safe_token_limit))

    def plan_summary(self, everything: bool = False) -> int:
        """
        How many messages a new summary should cover, or 0 if it isn't worth it.

        Cuts only at the start of a request, or between two steps of the current
        one, so a tool call always stays with its results. everything=True is
        for /compact, between two requests.
        """
        history = self.messages[1:]
        if everything:
            return len(history) if len(history) > self.summarized else 0
        span = self._request_span(history)
        if span is None:
            return 0
        cuts = [i for i in range(span[0] + 1) if self._starts_request(history, i)]
        at = span[1]
        for block in self._blocks(history[span[1]:]):
            if at > span[1]:
                cuts.append(at)
            at += len(block)
        cuts = [i for i in cuts if i > self.summarized]
        keep = self.safe_token_limit * KEEP_RECENT
        sizes = [self._estimate_tokens(m) for m in history]
        worth = self.safe_token_limit * WORTH_IT
        cuts = [i for i in cuts if sum(sizes[self.summarized:i]) >= worth]
        return next((i for i in cuts if sum(sizes[i:]) <= keep), cuts[-1] if cuts else 0)

    @staticmethod
    def _starts_request(history: List[Dict[str, Any]], i: int) -> bool:
        """Whether a request starts here: a user message, or the system notes before one."""
        if i and history[i - 1].get("role") == "system":
            return False
        return history[i].get("role") in ("user", "system")

    def text_to_summarize(self, count: int) -> str:
        """The messages a summary of the first `count` has to cover, as plain text."""
        parts = [f"SUMMARY SO FAR:\n{self.summary}"] if self.summary else []
        for msg in self.messages[1 + self.summarized:1 + count]:
            role, content = msg.get("role"), str(msg.get("content") or "")
            if role == "tool":
                if len(content) > SUMMARY_TOOL_CHARS:
                    content = content[:SUMMARY_TOOL_CHARS] + f"... [{len(content)} chars in total]"
                parts.append(f"TOOL RESULT:\n{content}")
                continue
            if content:
                parts.append(f"{str(role).upper()}:\n{content}")
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function", {})
                parts.append(f"TOOL CALL: {fn.get('name')} {_shorten_args(fn.get('arguments') or '{}')}")
        text = "\n\n".join(parts)
        room = int(self.safe_token_limit * 4 * 0.8)
        if len(text) > room:
            half = room // 2
            text = text[:half] + "\n\n... [middle left out] ...\n\n" + text[-half:]
        return text

    def set_summary(self, summary: str, count: int) -> None:
        self.summary, self.summarized, self.last_prompt = summary, count, 0

    def rewind(self, length: int) -> None:
        """Go back to the first `length` messages, the system prompt included."""
        self.messages = self.messages[:length]
        self.last_prompt = 0
        if self.summarized > length - 1:        # it tells of things that are gone now
            self.summary, self.summarized = "", 0

    def restore(self, messages: List[Dict[str, Any]]):
        """Go on with an earlier conversation, given without its system prompt."""
        self.messages = [self.system_prompt] + list(messages)
        self.set_summary("", 0)

    def set_system_prompt(self, system_prompt: Dict[str, str]):
        """Swap the system prompt (e.g. new project notes) without losing history."""
        self.system_prompt = system_prompt
        self.messages[0] = system_prompt

    def clear(self):
        self.messages = [self.system_prompt]
        self.set_summary("", 0)
