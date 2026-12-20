"""
Run Ouro on one task in an isolated container, and grade Polyglot and smoke tasks.

Both kinds of task work the same way: the agent starts in a git repository,
and whatever it changed is collected as a patch. The patch is then graded in
a fresh container, so nothing else the agent did can affect the result.

Polyglot and smoke tasks get two tries, as in Aider's own benchmark: if the
first one fails, the agent sees the failed tests once and can fix its code.
Many exercises expect details their instructions don't mention, such as the
type of the result, so a single blind try would partly measure guessing.
SWE-bench tasks get one try, as its rules require.
"""
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import tasklib
from ouro.tool_registry import shorten
from sandbox.docker_env import DISABLED_TOOLS, IMAGE, RUNTIME, RUNTIME_PYTHON, Container, text

GIT = ("git", "-c", "safe.directory=*", "-c", "user.name=eval", "-c", "user.email=eval@localhost",
       "-c", "core.autocrlf=false")

# Never part of a fix: caches, the plan tool's file, and files that could change how tests run.
IGNORED = ("**/__pycache__/**", "**/.pytest_cache/**", "active_plan.json")
TEST_CONFIG = ("conftest.py", "**/conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml",
               f"{tasklib.HIDDEN_TESTS_DIR}/**")

SWE_PROMPT = (
    "Fix the GitHub issue below in this repository. Change the library's source code, not its tests. "
    "The project's environment is already installed.\n\n<issue>\n{issue}\n</issue>\n"
)
RETRY_PROMPT = (
    "The tests for this task were run on your code and did not pass. Their output is below.\n\n"
    "<test_output>\n{output}\n</test_output>\n\n"
    "The tests are correct. Fix the code to pass them, without special-casing the tests. "
    "Keep the names of existing functions and classes. For reference, this was the task:\n\n{task}"
)
TEST_OUTPUT_CHARS = 8000
TESTBED_PATH = ("/opt/miniconda3/envs/testbed/bin:/opt/miniconda3/bin:"
                "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")


def run_agent(task, attempt, out_dir, agent_src, proxy, time_limit, max_turns):
    """Let Ouro work on a task. Writes its log, result and patch to out_dir and returns the result."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    swe = task["kind"] == "swebench"
    (out_dir / "task.md").write_text(task["prompt"], encoding="utf-8")
    workdir = "/testbed" if swe else "/work"
    env = {
        "OURO_SANDBOX": "1",
        "OPENAI_BASE_URL": f"http://proxy:8080/t/{attempt}/v1",
        "OPENAI_API_KEY": "held-by-the-proxy",
        "MODEL_ID": task["model"],
        "OURO_VARIANT": task["variant"],
        "OURO_RUN_LOG_DIR": "/out/log",
        "OURO_DISABLED_TOOLS": DISABLED_TOOLS,
        "OURO_MAX_TURNS": str(max_turns),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUTF8": "1",
        "OURO_TRIES": "1" if swe else "2",
    }
    if swe:
        env["PATH"] = TESTBED_PATH
    mounts = [f"{RUNTIME}:/rt:ro", f"{Path(agent_src).as_posix()}:/ouro:ro", f"{out_dir.as_posix()}:/out"]

    with Container(task["image"] if swe else IMAGE, proxy.network, mounts, env) as box:
        if not swe:
            box.exec("mkdir", "-p", workdir, check=True)
            box.copy_in(task["repo"], workdir)
            box.exec(*GIT, "init", "-q", workdir=workdir, check=True)
            box.exec(*GIT, "add", "-A", workdir=workdir, check=True)
            box.exec(*GIT, "commit", "-q", "-m", "start", workdir=workdir, check=True)
        base = text(box.exec(*GIT, "rev-parse", "HEAD", workdir=workdir, check=True)).strip()

        def save_patch():
            box.exec(*GIT, "add", "-A", workdir=workdir, check=True)
            skip = IGNORED if swe else IGNORED + TEST_CONFIG
            patch = box.exec(*GIT, "diff", "--cached", "--binary", base, "--", ".",
                             *(f":(exclude,glob){p}" for p in skip), workdir=workdir, check=True).stdout
            (out_dir / "patch.diff").write_bytes(patch)
            return patch.decode("utf-8", "replace")

        timed_out = False

        def agent_process():
            nonlocal timed_out
            try:
                proc = box.exec("timeout", "-k", "10", str(time_limit), RUNTIME_PYTHON, "/ouro/agent_entry.py",
                                workdir=workdir, timeout=time_limit + 60)
                timed_out = proc.returncode in (124, 137)
                (out_dir / "agent_output.txt").write_bytes(proc.stdout + proc.stderr)
            except subprocess.TimeoutExpired:
                timed_out = True

        worker = threading.Thread(target=agent_process)
        worker.start()
        first_verdict = None
        if not swe:
            first_verdict = between_tries(task, out_dir, worker, save_patch)
        worker.join()
        patch = save_patch()

    results = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(out_dir.glob("result-*.json"))]
    result = results[-1] if results else {
        "status": "crashed", "stats": {}, "error": "no result written; see agent_output.txt"}
    result["stats"] = {"tool_calls": sum(r["stats"].get("tool_calls", 0) for r in results)}
    if timed_out:
        result["status"] = "timeout"
    result["solved_first"] = first_verdict == "solved"
    result["patch_lines"] = count_patch_lines(patch)
    return result


def between_tries(task, out_dir, worker, save_patch):
    """After the first try, grade it and tell the waiting agent to stop or continue. Returns the verdict."""
    first = out_dir / "result-1.json"
    while not first.exists():
        if not worker.is_alive():
            return None
        time.sleep(0.3)
    if json.loads(first.read_text(encoding="utf-8"))["status"] in ("crashed", "error"):
        return None     # the agent already stopped
    message, verdict = "", "grader_error"
    try:
        save_patch()
        _, verdict = grade_local(task, out_dir)
        for name in ("patch.diff", "test_output.txt"):
            file = out_dir / name
            file.with_name(file.stem + "-1" + file.suffix).write_bytes(file.read_bytes())
        if verdict != "solved":
            output = (out_dir / "test_output.txt").read_text(encoding="utf-8", errors="replace")
            message = RETRY_PROMPT.format(output=shorten(output, TEST_OUTPUT_CHARS), task=task["prompt"])
    finally:
        # Always answer, or the agent would wait until its time limit.
        part = out_dir / "reply-1.part"
        part.write_text(json.dumps({"message": message}), encoding="utf-8")
        os.replace(part, out_dir / "reply-1.json")
    return verdict


def count_patch_lines(patch):
    """Added plus removed lines in a diff."""
    return sum(1 for line in patch.splitlines()
               if line[:1] in "+-" and line[:4] not in ("+++ ", "--- ") and line[:1])


def grade_local(task, out_dir, timeout=120):
    """Apply the patch to a fresh copy of the starting code and run the hidden tests, with no network."""
    out_dir = Path(out_dir)
    patch = (out_dir / "patch.diff").read_bytes()
    with Container(IMAGE) as box:
        box.exec("mkdir", "-p", "/grade", check=True)
        box.copy_in(task["repo"], "/grade")
        if patch.strip():
            applied = box.exec("git", "apply", "-", workdir="/grade", data=patch)
            if applied.returncode != 0:
                (out_dir / "test_output.txt").write_bytes(applied.stderr)
                return False, "patch_failed"
        hidden = f"/grade/{tasklib.HIDDEN_TESTS_DIR}"
        box.exec("mkdir", "-p", hidden, check=True)
        box.copy_in(task["tests"], hidden)
        proc = box.exec("timeout", "-k", "5", str(timeout), "python", "-m", "pytest", "-q",
                        "-p", "no:cacheprovider", tasklib.HIDDEN_TESTS_DIR, workdir="/grade", timeout=timeout + 60)
    (out_dir / "test_output.txt").write_bytes(proc.stdout + proc.stderr)
    # The summary line must be there too, so code that exits early can't pass as success.
    lines = text(proc).strip().splitlines()
    passed = proc.returncode == 0 and bool(lines) and " passed" in lines[-1]
    return passed, "solved" if passed else "tests_failed"
