"""
Run Ouro on a set of tasks, grade every attempt and report the score.

    python eval/run_suite.py polyglot-dev --repeat 3 --budget 2
    python eval/run_suite.py swebench --budget 2
    python eval/run_suite.py smoke --fake oracle       # no API key, no cost

Sets: smoke, polyglot-dev, polyglot-heldout, swebench.

Results go to results/<run id>/: results.csv, summary.json and one folder per
attempt with the run log, patch and test output. Running the same --run-id
again continues where it stopped.

NVIDIA's free API has no cost, so only the step and time limits apply there.
OpenRouter's free models (ids ending in ':free') have a daily request limit: an
attempt only starts when enough requests are left to finish it, and the rest
wait for the next day. Use a low --max-turns with those, such as 20.

Polyglot and smoke tasks get two tries; see run_task.py.

--fake tests the pipeline without a model: 'oracle' submits the reference
solution (every task must be solved), 'idle' does nothing (none may be), and
'second' submits the solution only after seeing the failed tests.
"""
import argparse
import csv
import json
import shutil
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

EVAL = Path(__file__).resolve().parent
ROOT = EVAL.parent
for p in (str(ROOT), str(EVAL), str(EVAL / "swebench")):
    if p not in sys.path:
        sys.path.insert(0, p)

import tasklib  # noqa: E402
from run_task import SWE_PROMPT, grade_local, run_agent  # noqa: E402
from sandbox import docker_env  # noqa: E402

RESULTS = ROOT / "results"
SETS = ("smoke", "polyglot-dev", "polyglot-heldout", "swebench")
# Attempts that say nothing about the agent. Not counted, and retried on the next run.
NOT_COUNTED = ("model_error", "crashed", "grader_error")
# One model call taking longer than this (with retries) means the provider was busy.
BUSY_SECONDS = 300
FIELDS = ("task", "attempt", "outcome", "solved", "solved_first", "cost", "prompt_tokens", "completion_tokens",
          "model_calls", "tool_calls", "seconds", "patch_lines", "hosts", "error")


def load_set(name, model):
    """The tasks of a set, each as a dict the runner understands."""
    if name == "swebench":
        data = json.loads((EVAL / "swebench" / "heldout_mini.json").read_text(encoding="utf-8"))
        return [{"id": t["instance_id"], "kind": "swebench", "model": model, "image": t["image"],
                 "prompt": SWE_PROMPT.format(issue=t["problem_statement"])} for t in data["tasks"]]
    if name == "smoke":
        root, ids = tasklib.SMOKE_TASKS, tasklib.task_ids(tasklib.SMOKE_TASKS)
    else:
        root = tasklib.POLYGLOT_TASKS
        if not tasklib.task_ids(root):
            raise SystemExit("Polyglot tasks are missing; run: python eval/polyglot/fetch_tasks.py")
        splits = json.loads((EVAL / "polyglot" / "splits.json").read_text(encoding="utf-8"))
        ids = splits["development" if name == "polyglot-dev" else "heldout"]
    return [{"id": i, "kind": "local", "model": model, "repo": root / i / "repo", "tests": root / i / "tests",
             "solution": root / i / "solution",
             "prompt": (root / i / "task.md").read_text(encoding="utf-8")} for i in ids]


def keep_awake(on):
    """Stop Windows from going to sleep by itself during a run; sleep would cut attempts short."""
    if sys.platform == "win32":
        import ctypes
        continuous, system_required = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(continuous | (system_required if on else 0))


def request_spacing(config):
    """Seconds to leave between requests, just under what the free APIs allow per minute."""
    if config.IS_NVIDIA:
        return 2.0      # about 40 a minute, less when it is busy
    if config.IS_OPENROUTER and config.MODEL_ID.endswith(":free"):
        return 3.2      # 20 a minute
    return 0.0


def free_requests_left(api_key):
    """How many free-model requests OpenRouter still allows today, or None if it doesn't say."""
    req = urllib.request.Request("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {api_key}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.load(resp)["data"]
        return (data.get("free_model_daily_requests") or {}).get("remaining")
    except (OSError, ValueError, KeyError):
        return None


def fake_replies(task, mode):
    """Canned model replies for --fake."""
    done = {"role": "assistant", "content": "Done."}
    if mode == "idle":
        return [done]
    if mode == "second":
        return [done, *fake_replies(task, "oracle")]
    calls = []
    if task["kind"] == "swebench":
        gold = EVAL / "swebench/.grader/logs/run_evaluation/heldout_mini-gold/gold" / task["id"] / "patch.diff"
        if not gold.exists():
            raise SystemExit("run eval/swebench/check_tasks.py heldout_mini.json first; the oracle uses its patches")
        command = "git apply - <<'OURO_EOF'\n" + gold.read_text(encoding="utf-8").rstrip("\n") + "\nOURO_EOF"
        calls.append(("bash_tool", {"command": command}))
    else:
        for f in sorted(task["solution"].rglob("*.py")):
            calls.append(("write_file", {"file_path": f.relative_to(task["solution"]).as_posix(),
                                         "content": f.read_text(encoding="utf-8")}))
    return [{"role": "assistant", "content": None, "tool_calls": [
        {"id": f"c{n}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        for n, (name, args) in enumerate(calls)]}, done]


def classify(status, capped, has_patch, graded):
    """One word for how an attempt ended. `graded` is the grader's verdict."""
    if graded == "solved":
        return "solved"
    if status == "crashed" or graded == "grader_error":
        return status if status == "crashed" else graded
    if capped:
        return "cost_cap"
    if status == "error":
        return "model_error"
    if status in ("timeout", "step_limit"):
        return status
    return graded if has_patch else "no_patch"


grader_lock = threading.Lock()


def grade_swebench(task_id, attempt_dir, run_id, attempt):
    """Grade one patch with the official grader and return the verdict."""
    import check_tasks

    patch = (attempt_dir / "patch.diff").read_bytes().decode("utf-8", "replace")
    if not patch.strip():
        return "no_patch"
    with grader_lock:
        check_tasks.ensure_image()
        check_tasks.WORK.mkdir(exist_ok=True)
        grade_id = f"{run_id}-{task_id}-{attempt}-{int(time.time())}"
        predictions = check_tasks.WORK / f"{grade_id}.jsonl"
        predictions.write_bytes((json.dumps({
            "instance_id": task_id, "model_name_or_path": "ouro", "model_patch": patch}) + "\n").encode("utf-8"))
        report = check_tasks.run_grader("SWE-bench/SWE-bench_Verified", [task_id], str(predictions), grade_id, 1, 1800,
                                        quiet=True)
    if task_id in report.get("resolved_ids", []):
        return "solved"
    return "tests_failed" if task_id in report.get("unresolved_ids", []) else "grader_error"


def summarize(rows, total_tasks):
    """Score, spread and efficiency over the attempts that count."""
    counted = [r for r in rows if r["outcome"] not in NOT_COUNTED]
    solved = [r for r in counted if r["solved"]]
    cost = sum(r["cost"] for r in rows)
    # The spread between repeats, from repeats where every task counted.
    rates = []
    for attempt in sorted({r["attempt"] for r in counted}):
        group = [r for r in counted if r["attempt"] == attempt]
        if len(group) == total_tasks:
            rates.append(100 * sum(r["solved"] for r in group) / len(group))
    outcomes = {}
    for r in rows:
        outcomes[r["outcome"]] = outcomes.get(r["outcome"], 0) + 1
    n = len(counted) or 1
    return {
        "attempts": len(rows),
        "counted": len(counted),
        "solved": len(solved),
        "solve_rate": round(100 * len(solved) / n, 1) if counted else None,
        "first_try_rate": round(100 * sum(r.get("solved_first", False) for r in counted) / n, 1) if counted else None,
        "rate_per_repeat": [round(r, 1) for r in rates],
        "spread": round(statistics.stdev(rates), 1) if len(rates) > 1 else None,
        "outcomes": dict(sorted(outcomes.items())),
        "total_cost": round(cost, 4),
        "cost_per_attempt": round(cost / len(rows), 5) if rows else None,
        "cost_per_solved": round(cost / len(solved), 5) if solved else None,
        "mean_tokens": round(sum(r["prompt_tokens"] + r["completion_tokens"] for r in counted) / n),
        "mean_model_calls": round(sum(r["model_calls"] for r in counted) / n, 1),
        "mean_seconds": round(sum(r["seconds"] for r in counted) / n, 1),
    }


def print_summary(s):
    print("\n" + "=" * 60)
    if s["solve_rate"] is None:
        print("No attempts counted.")
    else:
        print(f"Solved {s['solved']} of {s['counted']} attempts: {s['solve_rate']}%"
              f"  (without seeing failed tests: {s['first_try_rate']}%)")
    if s["spread"] is not None:
        print(f"Per repeat: {s['rate_per_repeat']}  (spread ±{s['spread']} points)")
    print("Outcomes: " + ", ".join(f"{k} {v}" for k, v in s["outcomes"].items()))
    per_solved = f"${s['cost_per_solved']:.4f}" if s["cost_per_solved"] is not None else "n/a"
    print(f"Cost: ${s['total_cost']:.4f} total, {per_solved} per solved task")
    print(f"Per attempt: {s['mean_tokens']} tokens, {s['mean_model_calls']} model calls, {s['mean_seconds']}s")


class Suite:
    def __init__(self, run_dir, budget):
        self.run_dir, self.budget = run_dir, budget
        self.file = run_dir / "results.jsonl"
        self.rows = []
        if self.file.exists():
            for line in self.file.read_text(encoding="utf-8").splitlines():
                self.rows.append(json.loads(line))
            # Keep the latest row per attempt; retry the ones that didn't count.
            latest = {(r["task"], r["attempt"]): r for r in self.rows}
            self.rows = [r for r in latest.values() if r["outcome"] not in NOT_COUNTED]
        self.lock = threading.Lock()
        self.errors_in_a_row = 0
        self.stop = ""

    def done(self, task, attempt):
        return any(r["task"] == task and r["attempt"] == attempt for r in self.rows)

    def add(self, row):
        with self.lock:
            self.rows.append(row)
            with open(self.file, "a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
            failed_call = row["outcome"] in ("model_error", "crashed")
            self.errors_in_a_row = self.errors_in_a_row + 1 if failed_call else 0
            if self.errors_in_a_row >= 3:
                self.stop = f"3 attempts in a row failed to run: {row['error'][:300]}"
            if self.budget and sum(r["cost"] for r in self.rows) >= self.budget:
                self.stop = f"the ${self.budget} budget is used up"

    def save(self, total_tasks):
        self.rows.sort(key=lambda r: (r["attempt"], r["task"]))
        self.file.write_text("".join(json.dumps(r) + "\n" for r in self.rows), encoding="utf-8")
        with open(self.run_dir / "results.csv", "w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, FIELDS)
            writer.writeheader()
            writer.writerows(self.rows)
        summary = summarize(self.rows, total_tasks)
        (self.run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("set", choices=SETS)
    parser.add_argument("--repeat", type=int, default=1, help="attempts per task")
    parser.add_argument("--only", nargs="*", default=[], help="run only these tasks")
    parser.add_argument("--run-id", help="name of the results folder; reuse one to continue it")
    parser.add_argument("--workers", type=int, default=1, help="tasks at the same time")
    parser.add_argument("--cost-cap", type=float, default=0.10, help="dollars per attempt")
    parser.add_argument("--budget", type=float, default=1.0, help="dollars for the whole run; 0 for no limit")
    parser.add_argument("--time-limit", type=int, default=900, help="seconds per attempt")
    parser.add_argument("--max-turns", type=int, help="model calls per try (default 40, or 60 for swebench)")
    parser.add_argument("--variant", default="v000", help="prompt variant to run (a folder in variants/)")
    parser.add_argument("--fake", choices=("oracle", "idle", "second"))
    args = parser.parse_args()
    tries = 1 if args.set == "swebench" else 2
    args.max_turns = args.max_turns or (60 if args.set == "swebench" else 40)

    from ouro.utils.config import Config
    if not args.fake and not Config.OPENAI_API_KEY:
        raise SystemExit("No API key. Set NVIDIA_API_KEY or OPENROUTER_API_KEY in .env, or use --fake oracle to test the pipeline.")
    if not args.fake and not (Config.IS_OPENROUTER or Config.IS_NVIDIA):
        raise SystemExit("The runner needs NVIDIA (free) or OpenRouter (reports its cost); "
                         "with another provider the cost limits wouldn't work.")
    model = "fake" if args.fake else Config.MODEL_ID

    if model.endswith(":free") and args.workers > 1:
        raise SystemExit("use --workers 1 with a free model, so attempts don't compete for its daily requests")

    from ouro.utils.prompts import load_prompts
    try:
        load_prompts(args.variant)
    except ValueError as e:
        raise SystemExit(str(e))

    tasks = [{**t, "variant": args.variant} for t in load_set(args.set, model)]
    unknown = set(args.only) - {t["id"] for t in tasks}
    if unknown:
        raise SystemExit(f"not in {args.set}: {', '.join(sorted(unknown))}")
    tasks = [t for t in tasks if not args.only or t["id"] in args.only]

    label = f"fake-{args.fake}" if args.fake else model.split("/")[-1]
    run_id = args.run_id or f"{time.strftime('%Y%m%d-%H%M%S')}-{args.set}-{label}"
    run_dir = RESULTS / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    commit = subprocess.run(["git", "describe", "--always", "--dirty"], cwd=ROOT, capture_output=True, text=True)
    config = {"set": args.set, "variant": args.variant, "model": model, "endpoint": "" if args.fake else Config.OPENAI_BASE_URL, "commit": commit.stdout.strip(), "repeat": args.repeat,
              "cost_cap": args.cost_cap, "time_limit": args.time_limit, "max_turns": args.max_turns, "tries": tries,
              "context_limit": Config.MODEL_CONTEXT_LIMIT, "temperature": Config.TEMPERATURE,
              "provider_order": list(Config.PROVIDER_ORDER), "tasks": [t["id"] for t in tasks]}
    config_file = run_dir / "config.json"
    if config_file.exists():
        old = json.loads(config_file.read_text(encoding="utf-8"))
        changed = [k for k in config if k not in ("repeat", "commit") and old.get(k) != config[k]]
        if docker_env.agent_changed(run_dir / "agent", args.variant):
            changed.append("Ouro's code")
        if changed:
            raise SystemExit(f"run '{run_id}' used different settings ({', '.join(changed)}); pick a new --run-id")
    config_file.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")

    docker_env.ensure_image()
    docker_env.ensure_runtime()
    agent_src = run_dir / "agent"
    docker_env.stage_agent(agent_src, args.variant)
    if args.set == "swebench":
        import check_tasks
        check_tasks.pull_images(tasks)

    suite = Suite(run_dir, args.budget)
    todo = [(t, n) for n in range(1, args.repeat + 1) for t in tasks if not suite.done(t["id"], n)]
    print(f"{run_id}: {len(todo)} attempts to run ({len(suite.rows)} already done), model {model}")
    fake_dir = None
    if args.fake:
        fake_dir = run_dir / "fake"
        fake_dir.mkdir(exist_ok=True)
        for t, n in todo:
            (fake_dir / f"{t['id']}.{n}.json").write_text(json.dumps(fake_replies(t, args.fake)), encoding="utf-8")

    def attempt_one(task, n, proxy):
        if suite.stop:
            return
        if model.endswith(":free"):
            left = free_requests_left(Config.OPENAI_API_KEY)
            needed = tries * (args.max_turns + 1)
            if left is not None and left < needed:
                suite.stop = f"{left} free requests are left today and an attempt may need {needed}; the limit resets daily"
                return
        out = run_dir / task["id"] / str(n)
        shutil.rmtree(out, ignore_errors=True)      # files of an earlier, interrupted attempt
        start = time.time()
        try:
            result = run_agent(task, f"{task['id']}.{n}", out, agent_src, proxy, args.time_limit, args.max_turns)
        except Exception as e:
            result = {"status": "crashed", "stats": {}, "patch_lines": 0, "error": str(e)}
        seconds = round(time.time() - start, 1)
        usage = proxy.usage(f"{task['id']}.{n}")
        row = {"task": task["id"], "attempt": n, "outcome": "", "solved": False,
               "solved_first": result.get("solved_first", False),
               "cost": round(usage.get("cost", 0.0), 6), "prompt_tokens": usage.get("prompt_tokens", 0),
               "completion_tokens": usage.get("completion_tokens", 0), "model_calls": usage.get("calls", 0),
               "tool_calls": result["stats"].get("tool_calls", 0), "seconds": seconds,
               "patch_lines": result["patch_lines"], "hosts": " ".join(usage.get("hosts", [])),
               "error": (usage.get("last_error") or result.get("error") or "")[:500]}
        capped = usage.get("capped", False)
        if result["status"] == "timeout" and usage.get("slowest", 0) > BUSY_SECONDS:
            result["status"] = "error"      # time ran out while waiting for the provider, not because of Ouro
            row["error"] = row["error"] or "ran out of time while the provider was busy"
        graded = "crashed"
        if result["status"] != "crashed":
            try:
                if task["kind"] == "swebench":
                    graded = grade_swebench(task["id"], out, run_id, n)
                else:
                    _, graded = grade_local(task, out)
            except Exception as e:
                graded, row["error"] = "grader_error", str(e)[:500]
        row["outcome"] = classify(result["status"], capped, result["patch_lines"] > 0, graded)
        row["solved"] = row["outcome"] == "solved"
        if tries == 1:
            row["solved_first"] = row["solved"]
        suite.add(row)
        tried = " (first try)" if row["solved_first"] else ""
        print(f"  {'SOLVED' if row['solved'] else 'failed'}  {task['id']} #{n}  {row['outcome']}{tried}"
              f"  ${row['cost']:.4f}  {row['model_calls']} calls  {seconds:.0f}s", flush=True)

    if todo:
        with docker_env.Proxy(Config.OPENAI_BASE_URL, Config.OPENAI_API_KEY, model, args.cost_cap,
                              Config.PROVIDER_ORDER if Config.IS_OPENROUTER else (),
                              0.0 if args.fake else request_spacing(Config), fake_dir) as proxy:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                for f in [pool.submit(attempt_one, t, n, proxy) for t, n in todo]:
                    f.result()
    summary = suite.save(len(tasks))
    print_summary(summary)
    if suite.stop:
        print(f"Stopped early: {suite.stop}. Continue with --run-id {run_id}")
    print(f"Details: results/{run_id}/")
    return 1 if suite.stop else 0


if __name__ == "__main__":
    keep_awake(True)
    try:
        code = main()
    finally:
        keep_awake(False)
    sys.exit(code)
