"""Tests for the evaluation runner's rules. They need no Docker and no API key."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

EVAL = Path(__file__).resolve().parent.parent / "eval"
sys.path.insert(0, str(EVAL))

import run_suite  # noqa: E402
import run_task  # noqa: E402
from sandbox import docker_env, proxy  # noqa: E402


def row(task="a", attempt=1, outcome="solved", cost=0.01):
    return {"task": task, "attempt": attempt, "outcome": outcome, "solved": outcome == "solved", "cost": cost,
            "prompt_tokens": 100, "completion_tokens": 10, "model_calls": 2, "tool_calls": 1, "seconds": 5,
            "patch_lines": 3, "hosts": "", "error": ""}


@pytest.mark.parametrize("status, capped, has_patch, graded, expected", [
    ("finished", False, True, "solved", "solved"),
    ("finished", False, True, "tests_failed", "tests_failed"),
    ("finished", False, False, "tests_failed", "no_patch"),
    ("step_limit", False, True, "tests_failed", "step_limit"),
    ("timeout", False, True, "solved", "solved"),           # finished work counts even if time ran out
    ("error", True, True, "tests_failed", "cost_cap"),
    ("error", False, True, "tests_failed", "model_error"),  # the provider failed, not the agent
    ("crashed", False, False, "crashed", "crashed"),
    ("finished", False, True, "grader_error", "grader_error"),
])
def test_classify(status, capped, has_patch, graded, expected):
    assert run_suite.classify(status, capped, has_patch, graded) == expected


def test_summary_rate_spread_and_cost_per_solved():
    rows = [row("a", 1), row("b", 1, "tests_failed"), row("a", 2), row("b", 2)]
    s = run_suite.summarize(rows, total_tasks=2)
    assert s["solve_rate"] == 75.0
    assert s["rate_per_repeat"] == [50.0, 100.0]
    assert s["spread"] == pytest.approx(35.4)
    assert s["cost_per_solved"] == pytest.approx(0.04 / 3, abs=1e-5)


def test_failures_of_the_provider_do_not_count():
    s = run_suite.summarize([row("a"), row("b", outcome="model_error")], total_tasks=2)
    assert (s["solved"], s["counted"], s["solve_rate"]) == (1, 1, 100.0)
    assert s["rate_per_repeat"] == []      # an incomplete repeat says nothing about the spread


def test_summary_with_nothing_counted():
    assert run_suite.summarize([row(outcome="model_error")], 1)["solve_rate"] is None


def test_interrupted_run_continues_and_retries_uncounted(tmp_path):
    suite = run_suite.Suite(tmp_path, budget=0)
    suite.add(row("a"))
    suite.add(row("b", outcome="model_error"))
    again = run_suite.Suite(tmp_path, budget=0)
    assert again.done("a", 1)
    assert not again.done("b", 1)


def test_suite_stops_at_budget_and_after_repeated_errors(tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "y").mkdir()
    suite = run_suite.Suite(tmp_path / "x", budget=0.02)
    suite.add(row("a"))
    assert not suite.stop
    suite.add(row("b"))
    assert "budget" in suite.stop
    suite = run_suite.Suite(tmp_path / "y", budget=0)
    for n in range(3):
        suite.add(row("a", n, "model_error"))
    assert "3 attempts in a row" in suite.stop


def test_patch_lines_skip_headers():
    patch = "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1,2 @@\n-old\n+new\n+more\n same\n"
    assert run_task.count_patch_lines(patch) == 3
    assert run_task.count_patch_lines("") == 0


def test_swebench_tasks_have_everything_the_runner_needs():
    tasks = run_suite.load_set("swebench", "m")
    assert len(tasks) == 8
    for t in tasks:
        assert t["image"].startswith("swebench/")
        assert len(t["prompt"]) > len(run_task.SWE_PROMPT)


def test_agent_gets_only_its_own_source(tmp_path):
    docker_env.stage_agent(tmp_path / "agent")
    names = {p.name for p in (tmp_path / "agent").rglob("*")}
    assert "agent_entry.py" in names and "core.py" in names
    assert not {".env", "eval", "solution", "splits.json", ".git"} & names


@pytest.mark.parametrize("status, data, expected", [
    (500, {}, True),
    (502, {}, True),
    (429, {"error": {"message": "Rate limit exceeded: free-models-per-min"}}, True),
    (429, {"error": {"message": "Rate limit exceeded: free-models-per-day"}}, False),
    (401, {}, False),
    (402, {}, False),
])
def test_proxy_retries_only_what_can_recover(status, data, expected):
    assert proxy.retryable(status, data) is expected


@pytest.fixture
def clock(monkeypatch):
    """Time that only moves when the proxy sleeps."""
    now = [1000.0]
    monkeypatch.setattr(proxy, "time", SimpleNamespace(
        time=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))
    monkeypatch.setattr(proxy, "pause_until", 0.0)
    monkeypatch.setattr(proxy, "last_request", 0.0)
    return now


def test_proxy_gives_up_after_its_retries(monkeypatch, clock):
    calls = []
    monkeypatch.setattr(proxy, "forward", lambda body: calls.append(1) or (503, {}))
    assert proxy.call_model({})[0] == 503
    assert len(calls) == len(proxy.RETRY_WAITS) + 1


def test_too_many_requests_waits_longer_and_pauses_everyone(monkeypatch, clock):
    replies = iter([(429, {}), (429, {}), (200, {"choices": [{}]}), (200, {"choices": [{}]})])
    sent = []
    monkeypatch.setattr(proxy, "forward", lambda body: sent.append(clock[0]) or next(replies))
    assert proxy.call_model({})[0] == 200
    assert [sent[1] - sent[0], sent[2] - sent[1]] == pytest.approx(proxy.BUSY_WAITS[:2])
    proxy.pause_until = clock[0] + 50       # another attempt was told to slow down
    proxy.call_model({})
    assert sent[3] - sent[2] == pytest.approx(50)


def test_proxy_treats_an_empty_reply_as_a_failure(monkeypatch, clock):
    replies = iter([(200, {"error": {"message": "overloaded"}}), (200, {"choices": [{}]})])
    monkeypatch.setattr(proxy, "forward", lambda body: next(replies))
    assert proxy.call_model({}) == (200, {"choices": [{}]})


@pytest.mark.parametrize("nvidia, openrouter, model, per_minute", [
    (True, False, "nvidia/nemotron-3.5-lightning-30b-a3b", 40),
    (False, True, "z-ai/glm-5.3:free", 20),
])
def test_free_apis_are_paced_under_their_limit(nvidia, openrouter, model, per_minute):
    config = SimpleNamespace(IS_NVIDIA=nvidia, IS_OPENROUTER=openrouter, MODEL_ID=model)
    assert 60 / run_suite.request_spacing(config) < per_minute


def test_paid_models_are_not_paced():
    config = SimpleNamespace(IS_NVIDIA=False, IS_OPENROUTER=True, MODEL_ID="deepseek/deepseek-v4.1-flash")
    assert run_suite.request_spacing(config) == 0


def test_a_run_notices_when_ouros_code_changed(tmp_path):
    staged = tmp_path / "agent"
    assert not docker_env.agent_changed(staged)         # a new run
    docker_env.stage_agent(staged)
    assert not docker_env.agent_changed(staged)
    prompts = staged / "ouro" / "variants" / "v001" / "prompts.json"
    prompts.write_bytes(prompts.read_bytes().replace(b"\r\n", b"\n"))
    assert not docker_env.agent_changed(staged)         # line endings don't matter
    prompts.write_text("changed", encoding="utf-8")
    assert docker_env.agent_changed(staged)
