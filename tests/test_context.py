import json
from types import SimpleNamespace as NS

import pytest

from ouro.utils.context import ContextManager

SYSTEM = {"role": "system", "content": "system prompt"}


def assert_valid_sequence(messages):
    """The rules chat APIs enforce on tool calling."""
    assert messages[0]["role"] == "system"
    open_ids = set()
    for msg in messages[1:]:
        role = msg["role"]
        if role == "tool":
            assert msg["tool_call_id"] in open_ids, f"orphan tool result {msg['tool_call_id']}"
            open_ids.discard(msg["tool_call_id"])
            continue
        assert not open_ids, f"tool calls left unanswered: {open_ids}"
        if role == "assistant" and msg.get("tool_calls"):
            open_ids = {tc["id"] for tc in msg["tool_calls"]}
    assert not open_ids, f"tool calls left unanswered: {open_ids}"


def sdk_message(*ids, content=None):
    """Mimic an OpenAI SDK assistant message with tool calls."""
    calls = [NS(id=i, function=NS(name="read_file", arguments=json.dumps({"file_path": i}))) for i in ids]
    return NS(content=content, tool_calls=calls)


def test_sdk_message_is_stored_as_plain_dict():
    m = ContextManager(SYSTEM)
    m.add_tool_calls(sdk_message("a"))
    stored = m.messages[-1]
    assert stored == {
        "role": "assistant",
        "content": None,
        "tool_calls": [{"id": "a", "type": "function",
                        "function": {"name": "read_file", "arguments": '{"file_path": "a"}'}}],
    }
    json.dumps(stored)


def test_trimming_never_splits_tool_calls_from_results():
    # Reproduces the old bug: request + call dropped, one result kept.
    m = ContextManager(SYSTEM, model_limit=1000, max_output=100)
    m.add_message("user", "do it")
    m.add_tool_calls(sdk_message("a", "b"))
    m.add_message("tool", "x" * 3600, tool_call_id="a")
    m.add_message("tool", "y" * 100, tool_call_id="b")
    out = m.get_messages()
    assert_valid_sequence(out)
    assert any(msg["role"] == "user" for msg in out)


def test_latest_request_is_always_kept():
    m = ContextManager(SYSTEM, model_limit=4000, max_output=500)
    m.add_message("user", "old request")
    m.add_message("assistant", "old answer")
    m.add_message("user", "current request")
    for i in range(30):
        m.add_tool_calls(sdk_message(f"t{i}"))
        m.add_message("tool", "z" * 2000, tool_call_id=f"t{i}")
    out = m.get_messages()
    assert_valid_sequence(out)
    users = [msg["content"] for msg in out if msg["role"] == "user"]
    assert users == ["current request"]
    assert out[-1]["tool_call_id"] == "t29"   # newest work kept


def test_older_conversation_kept_when_it_fits():
    m = ContextManager(SYSTEM)
    m.add_message("user", "first")
    m.add_message("assistant", "answer")
    m.add_message("user", "second")
    assert [x["content"] for x in m.get_messages()[1:]] == ["first", "answer", "second"]


def test_worker_context_note_stays_with_request():
    m = ContextManager(SYSTEM, model_limit=3000, max_output=500)
    m.add_message("system", "[CONTEXT FROM ORCHESTRATOR] details")
    m.add_message("user", "task")
    for i in range(20):
        m.add_tool_calls(sdk_message(f"t{i}"))
        m.add_message("tool", "z" * 2000, tool_call_id=f"t{i}")
    out = m.get_messages()
    assert_valid_sequence(out)
    assert out[1]["content"].startswith("[CONTEXT FROM ORCHESTRATOR]")
    assert out[2]["content"] == "task"


def test_huge_tool_result_is_truncated():
    m = ContextManager(SYSTEM)
    m.add_message("tool", "q" * 100_000, tool_call_id="a")
    assert len(m.messages[-1]["content"]) < 25_000
    assert "truncated" in m.messages[-1]["content"]


def test_long_agent_session_stays_valid(monkeypatch):
    """Drive the real Agent loop for 20 turns with a fake model and large tool output."""
    import ouro.agents.core  # noqa: F401
    from ouro import agents
    from ouro import main

    agent = main.Agent(client=object(), log=False)
    agent.memory = ContextManager(agent.system_prompt, model_limit=8000, max_output=1000)

    sent = []
    turn = {"n": 0}

    def fake_llm(**kwargs):
        msgs = agent.memory.get_messages()
        assert_valid_sequence(msgs)
        sent.append(len(msgs))
        turn["n"] += 1
        if turn["n"] < 20:
            msg = sdk_message(f"c{turn['n']}a", f"c{turn['n']}b")
        else:
            msg = NS(content="done", tool_calls=None)
        return NS(choices=[NS(message=msg)])
        yield       # the real one is a generator too

    monkeypatch.setattr(agent, "_call_llm_with_retry", fake_llm)
    monkeypatch.setattr(agents.core, "execute_tool_call", lambda name, args: "w" * 5000)

    events = list(agent.chat("build it"))
    assert events[-2].type == "answer"
    assert events[-1].type == "stats"
    assert turn["n"] == 20


def test_old_steps_are_shortened_before_dropped():
    m = ContextManager(SYSTEM, model_limit=6000, max_output=500)
    m.add_message("user", "fix it")
    for i in range(12):
        m.add_tool_calls(sdk_message(f"t{i}"))
        m.add_message("tool", "z" * 4000, tool_call_id=f"t{i}")
    out = m.get_messages()
    assert_valid_sequence(out)
    tool_msgs = [x for x in out if x["role"] == "tool"]
    assert tool_msgs[-1]["content"] == "z" * 4000              # newest kept in full
    hidden = [x for x in tool_msgs if x["content"].startswith("[Earlier read_file output hidden")]
    assert len(hidden) >= 8                                     # most older steps kept, shortened
    assert len(tool_msgs) == 12                                 # nothing dropped
    assert m.messages[-1]["content"] == "z" * 4000              # stored history is untouched


def test_shortened_steps_keep_valid_arguments():
    m = ContextManager(SYSTEM, model_limit=3000, max_output=500)
    m.add_message("user", "write files")
    for i in range(4):
        calls = [NS(id=f"w{i}", function=NS(name="write_file",
                    arguments=json.dumps({"file_path": f"f{i}.py", "content": "x" * 3000})))]
        m.add_tool_calls(NS(content=None, tool_calls=calls))
        m.add_message("tool", "ok", tool_call_id=f"w{i}")
    out = m.get_messages()
    assert_valid_sequence(out)
    first_call = next(x for x in out if x.get("tool_calls"))
    args = json.loads(first_call["tool_calls"][0]["function"]["arguments"])
    assert args["file_path"] == "f0.py"
    assert len(args["content"]) < 400


def test_set_system_prompt_keeps_history():
    m = ContextManager(SYSTEM)
    m.add_message("user", "hello")
    m.set_system_prompt({"role": "system", "content": "new persona"})
    out = m.get_messages()
    assert out[0]["content"] == "new persona"
    assert out[1]["content"] == "hello"
