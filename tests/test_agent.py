"""Tests for the agent loop, tool output formatting, run logs and the smaller tool fixes."""
import json
import os
from types import SimpleNamespace as NS

import pytest

import ouro.agents.core  # noqa: F401
from ouro import agents
from ouro import main
from ouro import tool_registry
from ouro.agents.worker import WorkerAgent
from ouro.tool_registry import format_for_model, shorten
from ouro.utils import todos
from ouro.utils.config import Config, _env_int
from ouro.utils.prompts import PROMPT_TEMPLATES


def tool_message(*names):
    calls = [NS(id=f"{n}-{i}", function=NS(name=n, arguments="{}")) for i, n in enumerate(names)]
    return NS(content=None, tool_calls=calls)


def response(message, usage=None):
    return NS(choices=[NS(message=message, finish_reason="stop")], usage=usage)


# ── Tool output the model sees ─────────────────────────────────────

def test_bash_result_becomes_plain_text():
    raw = json.dumps({"stdout": "line 1\nline 2", "stderr": "warn", "exit_code": 1, "error": None})
    text = format_for_model("bash_tool", raw)
    assert text == "exit code: 1\nstdout:\nline 1\nline 2\nstderr:\nwarn"


def test_output_field_is_used_without_json():
    raw = json.dumps({"status": "success", "output": "a\nb", "matches": ["x"] * 50})
    assert format_for_model("grep_tool", raw) == "a\nb"


def test_error_is_shown():
    raw = json.dumps({"status": "failed", "error": "User rejected this tool call."})
    assert format_for_model("write_file", raw) == "Error: User rejected this tool call."


def test_plain_string_passes_through():
    assert format_for_model("x", "Error: Tool 'x' not found.") == "Error: Tool 'x' not found."


def test_long_output_keeps_start_and_end():
    text = "START" + "m" * 50_000 + "END"
    short = shorten(text, 1000)
    assert short.startswith("START") and short.endswith("END")
    assert "characters omitted" in short
    assert len(short) < 1200


def test_read_file_has_no_duplicate_content(sandbox):
    (sandbox / "a.py").write_text("x = 1\n", encoding="utf-8")
    from ouro.tools.read import read_file
    result = json.loads(read_file("a.py"))
    assert "raw_content" not in result
    assert "00001| x = 1" in result["output"]


# ── The agent loop ─────────────────────────────────────────────────

def make_agent(monkeypatch, replies, max_turns=None):
    """An agent whose model returns `replies` in order, and whose tools return 'ok'."""
    agent = main.Agent(client=object(), log=False, max_turns=max_turns)
    calls = []

    def fake_llm(messages=None, use_tools=True):
        calls.append({"messages": messages, "use_tools": use_tools})
        return replies[min(len(calls), len(replies)) - 1]
        yield       # the real one is a generator too

    monkeypatch.setattr(agent, "_call_llm_with_retry", fake_llm)
    monkeypatch.setattr(agents.core, "execute_tool_call",
                        lambda name, args: json.dumps({"status": "success", "output": f"{name} ok"}))
    return agent, calls


def test_tool_results_reach_the_model_as_text(monkeypatch):
    agent, _ = make_agent(monkeypatch, [response(tool_message("grep_tool")),
                                        response(NS(content="done", tool_calls=None))])
    events = list(agent.chat("find it"))
    assert [e.type for e in events] == ["tool_call", "tool_result", "answer", "stats"]
    assert events[1].content.startswith("{")                       # UI still gets JSON
    assert agent.memory.messages[-2]["content"] == "grep_tool ok"  # model gets text


def test_step_limit_asks_for_a_summary(monkeypatch):
    looping = response(tool_message("read_file"))
    summary = response(NS(content="I read files; the fix is not done.", tool_calls=None))
    agent, calls = make_agent(monkeypatch, [looping, looping, looping, summary], max_turns=3)
    events = list(agent.chat("big task"))
    types = [e.type for e in events]
    assert "info" in types
    assert types[-2:] == ["answer", "stats"]
    assert "step limit (3 steps)" in events[-2].content
    assert "the fix is not done" in events[-2].content
    assert calls[-1]["use_tools"] is False
    assert "step limit" in calls[-1]["messages"][-1]["content"]


def test_stats_total_tokens_and_cost(monkeypatch):
    usage = NS(prompt_tokens=100, completion_tokens=20, model_extra={"cost": 0.002})
    agent, _ = make_agent(monkeypatch, [response(tool_message("list_files", "grep_tool"), usage),
                                        response(NS(content="done", tool_calls=None), usage)])
    stats = list(agent.chat("look"))[-1].content
    assert stats["model_calls"] == 2
    assert stats["tool_calls"] == 2
    assert stats["prompt_tokens"] == 200
    assert stats["completion_tokens"] == 40
    assert stats["cost"] == pytest.approx(0.004)
    assert agent.session_usage.prompt_tokens == 200


def test_cost_is_none_when_provider_does_not_report_it(monkeypatch):
    agent, _ = make_agent(monkeypatch, [response(NS(content="hi", tool_calls=None),
                                                 NS(prompt_tokens=5, completion_tokens=1))])
    assert list(agent.chat("hi"))[-1].content["cost"] is None


def test_the_main_agent_uses_the_main_prompt(monkeypatch):
    agent, _ = make_agent(monkeypatch, [response(NS(content="answer", tool_calls=None))])
    list(agent.chat("first"))
    assert agent.role == "main"
    assert agent.memory.messages[0]["content"].startswith(PROMPT_TEMPLATES["main"])
    assert [m["content"] for m in agent.memory.messages[1:]] == ["first", "answer"]


def answers(events):
    return [e.content for e in events if e.type == "answer"]


def test_open_todo_items_get_one_reminder(monkeypatch):
    agent, calls = make_agent(monkeypatch, [response(NS(content="done", tool_calls=None))])
    monkeypatch.setattr(agents.core, "execute_tool_call", lambda name, args: (
        todos.write([{"content": "Write the test", "status": "pending"}]) or '{"status": "success"}'))
    replies = [response(tool_message("todo_write")), response(NS(content="finished", tool_calls=None)),
               response(NS(content="finished, really", tool_calls=None))]
    monkeypatch.setattr(agent, "_call_llm_with_retry",
                        lambda messages=None, use_tools=True: (calls.append(messages), replies.pop(0))[1]
                        or (yield))
    events = list(agent.chat("build it"))
    assert answers(events) == ["finished, really"]
    assert "Write the test" in calls[2][-1]["content"]          # the reminder, once


def test_an_old_todo_list_doesnt_hold_up_a_new_request(monkeypatch):
    agent, _ = make_agent(monkeypatch, [response(NS(content="hello", tool_calls=None))])
    todos.write([{"content": "Something from before", "status": "pending"}])
    assert answers(list(agent.chat("hi"))) == ["hello"]


def test_run_log_records_the_session(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "RUN_LOG_DIR", str(tmp_path))
    agent = main.Agent(client=object())
    replies = iter([response(tool_message("grep_tool"), NS(prompt_tokens=7, completion_tokens=3)),
                    response(NS(content="done", tool_calls=None))])

    def fake_llm(**kwargs):
        return next(replies)
        yield

    monkeypatch.setattr(agent, "_call_llm_with_retry", fake_llm)
    monkeypatch.setattr(agents.core, "execute_tool_call", lambda n, a: '{"output": "found"}')
    list(agent.chat("search"))

    files = os.listdir(tmp_path)
    assert len(files) == 1 and files[0].endswith(".jsonl")
    events = [json.loads(line) for line in open(tmp_path / files[0], encoding="utf-8")]
    kinds = [e["event"] for e in events]
    assert kinds == ["session_start", "request", "model_call", "tool_result",
                     "model_call", "answer", "request_done"]
    assert events[2]["prompt_tokens"] == 7
    assert events[3]["name"] == "grep_tool" and events[3]["content"] == "found"


def test_run_log_can_be_turned_off(monkeypatch, tmp_path):
    monkeypatch.setattr(Config, "RUN_LOG_DIR", "off")
    agent = main.Agent(client=object())
    assert agent.runlog.path is None


# ── Tool lists ─────────────────────────────────────────────────────

def tool_names(agent):
    return {t["function"]["name"] for t in agent.tools}


def test_a_general_subagent_can_change_files_but_not_start_agents():
    worker = WorkerAgent(client=object(), log=False)
    assert worker.role == "general"
    assert {"read_file", "edit_file", "bash_tool"} <= tool_names(worker)
    assert not {"spawn_agent", "prove_fix", "todo_write"} & tool_names(worker)
    assert worker.max_turns == Config.WORKER_MAX_TURNS


def test_an_explore_subagent_only_searches_and_reads():
    worker = WorkerAgent("explore", client=object(), log=False)
    assert tool_names(worker) == {"repo_map", "read_file", "grep_tool", "glob_tool", "list_files", "web_search", "fetch_url"}
    assert "SEARCH SUBAGENT" in worker.system_prompt["content"]


def test_unknown_subagent_types_are_refused():
    with pytest.raises(ValueError):
        WorkerAgent("coder", client=object(), log=False)


def test_disabled_tools_are_hidden(monkeypatch):
    monkeypatch.setattr(Config, "DISABLED_TOOLS", frozenset({"web_search", "fetch_url"}))
    agent = main.Agent(client=object(), log=False)
    assert not {"web_search", "fetch_url"} & tool_names(agent)
    assert "spawn_agent" in tool_names(agent)


def test_env_int_parsing(monkeypatch):
    monkeypatch.setenv("OURO_TEST_INT", "90")
    assert _env_int("OURO_TEST_INT", 5) == 90
    monkeypatch.setenv("OURO_TEST_INT", "lots")
    assert _env_int("OURO_TEST_INT", 5) == 5


# ── Prompts ────────────────────────────────────────────────────────

@pytest.mark.parametrize("role", ["main", "general"])
def test_agents_that_change_code_share_the_working_method(role):
    prompt = PROMPT_TEMPLATES[role]
    assert "HOW TO WORK" in prompt
    assert "Never weaken, skip or delete tests" in prompt
    assert "MANDATORY" not in prompt


def test_only_the_main_agent_is_told_about_todos_and_subagents():
    assert "todo_write" in PROMPT_TEMPLATES["main"] and "spawn_agent" in PROMPT_TEMPLATES["main"]
    assert "todo_write" not in PROMPT_TEMPLATES["general"]
    assert "edit_file" not in PROMPT_TEMPLATES["explore"]


# ── Smaller tool fixes ─────────────────────────────────────────────

@pytest.mark.parametrize("pattern", ["../*", "src/../../*", "/etc/*", "C:/Windows/*"])
def test_glob_stays_in_project(sandbox, pattern):
    from ouro.tools.glob import glob_tool
    result = json.loads(glob_tool(pattern))
    if os.name == "nt" or ":" not in pattern:       # "C:" is an ordinary folder name on Linux
        assert result["status"] == "failed"
    assert result["matches"] == []


def test_glob_hides_blocked_files(sandbox):
    (sandbox / ".env").write_text("SECRET=1", encoding="utf-8")
    (sandbox / "app.py").write_text("", encoding="utf-8")
    from ouro.tools.glob import glob_tool
    result = json.loads(glob_tool("*", exclude=None))
    hidden = json.loads(glob_tool(".*"))
    assert "app.py" in result["matches"]
    assert ".env" not in hidden["matches"]


def test_question_without_a_user_does_not_block(monkeypatch):
    monkeypatch.setattr(tool_registry, "_question_handler", None)
    from ouro.tools.question import question_tool
    result = json.loads(question_tool(["Which database?"]))
    assert result["status"] == "success"
    assert "reasonable assumption" in result["output"]


def test_question_uses_the_registered_handler(monkeypatch):
    monkeypatch.setattr(tool_registry, "_question_handler", lambda qs: ["Postgres"])
    from ouro.tools.question import question_tool
    result = json.loads(question_tool(["Which database?"]))
    assert result["answers"] == ["Postgres"]
    assert "A: Postgres" in result["output"]


# ── Provider selection ─────────────────────────────────────────────

from ouro.utils.config import (  # noqa: E402
    DEFAULT_NVIDIA_MODEL, DEFAULT_OPENROUTER_MODEL, NVIDIA_BASE_URL, OPENROUTER_BASE_URL, resolve_backend,
)


def test_openrouter_is_the_default():
    assert resolve_backend({"OPENROUTER_API_KEY": "or"}) == (OPENROUTER_BASE_URL, "or", DEFAULT_OPENROUTER_MODEL)
    assert resolve_backend({}) == (OPENROUTER_BASE_URL, "", DEFAULT_OPENROUTER_MODEL)


def test_openrouter_key_wins_over_an_old_base_url():
    env = {"OPENROUTER_API_KEY": "or", "OPENAI_BASE_URL": "https://old.example/v1", "OPENAI_API_KEY": "x"}
    assert resolve_backend(env)[:2] == (OPENROUTER_BASE_URL, "or")


def test_leftover_model_id_is_not_sent_to_openrouter():
    env = {"OPENROUTER_API_KEY": "or", "MODEL_ID": "qwen-3-235b-a22b-instruct-2507"}
    assert resolve_backend(env)[2] == DEFAULT_OPENROUTER_MODEL
    env["MODEL_ID"] = "z-ai/glm-5.3"
    assert resolve_backend(env)[2] == "z-ai/glm-5.3"
    env["OPENROUTER_MODEL"] = "qwen/qwen3.8-27b"
    assert resolve_backend(env)[2] == "qwen/qwen3.8-27b"


def test_nvidia_key_wins_and_ignores_other_providers_settings():
    env = {"NVIDIA_API_KEY": "nv", "OPENROUTER_API_KEY": "or", "OPENROUTER_MODEL": "z-ai/glm-5.3:free",
           "MODEL_ID": "old", "OPENAI_BASE_URL": "https://old.example/v1"}
    assert resolve_backend(env) == (NVIDIA_BASE_URL, "nv", DEFAULT_NVIDIA_MODEL)
    env["NVIDIA_MODEL"] = "qwen/qwen4-35b-a3b"
    assert resolve_backend(env)[2] == "qwen/qwen4-35b-a3b"
    env["NVIDIA_API_KEY"] = " "
    assert resolve_backend(env)[:2] == (OPENROUTER_BASE_URL, "or")


def test_custom_endpoint_without_openrouter_key():
    env = {"OPENAI_BASE_URL": "http://localhost:11434/v1", "OPENAI_API_KEY": "x", "MODEL_ID": "llama3"}
    assert resolve_backend(env) == ("http://localhost:11434/v1", "x", "llama3")


def test_provider_pinning(monkeypatch):
    from ouro.utils import llm
    monkeypatch.setattr(Config, "IS_OPENROUTER", True)
    monkeypatch.setattr(Config, "PROVIDER_ORDER", ())
    assert llm.extra_body() == {}
    monkeypatch.setattr(Config, "PROVIDER_ORDER", ("deepinfra", "together"))
    assert llm.extra_body() == {"provider": {"order": ["deepinfra", "together"], "allow_fallbacks": False}}
    monkeypatch.setattr(Config, "IS_OPENROUTER", False)
    assert llm.extra_body() == {}


def test_requests_carry_provider_pinning(monkeypatch):
    sent = {}

    class FakeCompletions:
        def create(self, **kwargs):
            sent.update(kwargs)
            return response(NS(content="hi", tool_calls=None))

    client = NS(chat=NS(completions=FakeCompletions()))
    monkeypatch.setattr(Config, "IS_OPENROUTER", True)
    monkeypatch.setattr(Config, "PROVIDER_ORDER", ("deepinfra",))
    agent = main.Agent(client=client, log=False)
    list(agent.chat("hi"))
    assert sent["extra_body"] == {"provider": {"order": ["deepinfra"], "allow_fallbacks": False}}
    assert sent["tool_choice"] == "auto"


def test_missing_key_message_mentions_openrouter(monkeypatch):
    from ouro.utils import llm
    monkeypatch.setattr(Config, "OPENAI_API_KEY", "")
    with pytest.raises(ValueError, match="OPENROUTER_API_KEY"):
        llm.make_client()


# ── Replies that neither call a tool nor answer ────────────────────

def test_cut_off_reply_is_not_taken_as_the_answer(monkeypatch):
    cut = NS(choices=[NS(message=NS(content="", tool_calls=None), finish_reason="length")], usage=None)
    agent, calls = make_agent(monkeypatch, [cut, response(NS(content="done", tool_calls=None))])
    events = list(agent.chat("task"))
    assert [e.content for e in events if e.type == "answer"] == ["done"]
    assert "length limit" in calls[1]["messages"][-1]["content"]
    assert calls[1]["messages"][-2]["content"] == "task"       # the request itself stays in place
    assert len(agent.memory.messages) == 3                     # the reminder isn't stored


def test_empty_replies_end_after_a_few_reminders(monkeypatch):
    agent, calls = make_agent(monkeypatch, [response(NS(content="", tool_calls=None))])
    events = list(agent.chat("task"))
    assert len(calls) == agents.core.MAX_NUDGES + 1
    assert events[-2].type == "answer"


def test_broken_tool_arguments_do_not_run_the_tool(monkeypatch):
    broken = NS(content=None, tool_calls=[NS(id="c1", function=NS(name="write_file", arguments='{"content": "abc'))])
    agent, _ = make_agent(monkeypatch, [response(broken), response(NS(content="done", tool_calls=None))])
    ran = []
    monkeypatch.setattr(agents.core, "execute_tool_call", lambda n, a: ran.append(n))
    list(agent.chat("task"))
    assert ran == []
    assert "not valid JSON" in agent.memory.messages[-2]["content"]
    assert json.loads(agent.memory.messages[2]["tool_calls"][0]["function"]["arguments"]) == {}


# ── Prompt variants ────────────────────────────────────────────────

from ouro.utils import prompts as prompt_module  # noqa: E402


def good_prompts(**changes):
    return {**{p: "text" for p in prompt_module.PARTS}, **changes}


def test_v001_is_valid_and_used_by_default():
    data = prompt_module.load_prompts()
    assert PROMPT_TEMPLATES["main"] == data["core"] + data["work"] + data["main"]
    assert PROMPT_TEMPLATES["explore"] == data["core"] + data["explore"]


@pytest.mark.parametrize("bad", [
    {"core": "only one part"},
    good_prompts(work=""),
    good_prompts(extra="x"),
    good_prompts(core="x" * prompt_module.MAX_CHARS),
    ["not", "a", "dict"],
])
def test_bad_prompts_are_rejected(bad):
    with pytest.raises(ValueError):
        prompt_module.check_prompts(bad)


def test_loading_a_variant(tmp_path, monkeypatch):
    monkeypatch.setattr(prompt_module, "VARIANTS_DIR", tmp_path)
    (tmp_path / "v002").mkdir()
    (tmp_path / "v002" / "prompts.json").write_text(json.dumps(good_prompts(core="new")), encoding="utf-8")
    assert prompt_module.load_prompts("v002")["core"] == "new"
    (tmp_path / "v002" / "prompts.json").write_text("{broken", encoding="utf-8")
    for variant in ("v001", "v002", "../v001", "latest"):
        with pytest.raises(ValueError):
            prompt_module.load_prompts(variant)


def test_busy_provider_is_not_reported_as_a_payment_problem(monkeypatch):
    agent = main.Agent(client=object(), log=False)

    def busy(**kwargs):
        raise Exception("Error code: 503 - PROVIDER_UNAVAILABLE: too many requests, even after waiting")

    agent.client = NS(chat=NS(completions=NS(create=busy)))
    monkeypatch.setattr(agents.core.time, "sleep", lambda s: pytest.fail("should not retry again"))
    message = next(e.content for e in agent.chat("hi") if e.type == "error")
    assert "too many requests" in message and "payment" not in message
