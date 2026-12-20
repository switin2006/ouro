"""
Check that the official SWE-bench grader works for every listed task:

  - with the real fix (gold patch), the task must be RESOLVED
  - with a patch that changes nothing relevant, it must NOT be resolved

An empty patch can't be used for the second check, because the grader skips
empty patches without running the tests. Instead a tiny patch adds one
unrelated text file, so the tests really run against unfixed code.

The grader itself runs in a Linux container (grader.Dockerfile), built on
first use, because it doesn't work correctly on Windows. Pass --native to
run it directly instead, e.g. on Linux.

Usage (Docker running; any Python 3.10+):
    python eval/swebench/check_tasks.py heldout_mini.json
    python eval/swebench/check_tasks.py heldout_mini.json --only django__django-11951

Results go to eval/swebench/checks/<list name>.json; grader logs go to
eval/swebench/.grader/ (not committed).
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / ".grader"
CHECKS = HERE / "checks"
IMAGE = "ouro-swebench-grader"
NATIVE = False

NOOP_PATCH = (
    "diff --git a/ouro_noop.txt b/ouro_noop.txt\n"
    "new file mode 100644\n"
    "--- /dev/null\n"
    "+++ b/ouro_noop.txt\n"
    "@@ -0,0 +1 @@\n"
    "+no change\n"
)


def ensure_image():
    """Build the grader container image if it isn't there yet."""
    found = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True)
    if found.returncode != 0:
        subprocess.run(
            ["docker", "build", "-t", IMAGE, "-f", str(HERE / "grader.Dockerfile"), str(HERE)],
            check=True,
        )


def pull_images(tasks):
    """Download each task's image first; the grader fails a task whose image is missing."""
    for t in tasks:
        image = t.get("image")
        if not image:
            continue
        found = subprocess.run(["docker", "image", "inspect", image], capture_output=True)
        if found.returncode != 0:
            print(f"pulling {image}")
            subprocess.run(["docker", "pull", "-q", image], check=True)


def run_grader(dataset, ids, predictions, run_id, workers, timeout, quiet=False):
    """Run the official grader and return its report (dict)."""
    WORK.mkdir(exist_ok=True)
    output = {"capture_output": True} if quiet else {}
    args = [
        "-m", "swebench.harness.run_evaluation",
        "-d", dataset, "-id", run_id,
        "--max_workers", str(workers), "-t", str(timeout), "-i", *ids,
    ]
    if NATIVE:
        cmd = [sys.executable, *args, "-p", predictions, "--report_dir", str(WORK)]
        subprocess.run(cmd, cwd=WORK, check=False, **output)
    else:
        # Paths as the grader container sees them: eval/swebench is mounted at /work.
        inside = predictions if predictions == "gold" else f"/work/.grader/{Path(predictions).name}"
        cmd = [
            "docker", "run", "--rm",
            "-v", "/var/run/docker.sock:/var/run/docker.sock",
            "-v", f"{HERE.as_posix()}:/work",
            IMAGE, "python", *args, "-p", inside, "--report_dir", "/work/.grader",
        ]
        subprocess.run(cmd, check=False, **output)
    reports = sorted(WORK.glob(f"*.{run_id}.json"), key=lambda p: p.stat().st_mtime)
    if not reports:
        raise SystemExit(f"grader wrote no report for run {run_id}; see logs in {WORK}")
    return json.loads(reports[-1].read_text(encoding="utf-8"))


def check_list(list_file, only, workers, timeout):
    data = json.loads((HERE / list_file).read_text(encoding="utf-8"))
    dataset = data["dataset"]
    ids = [t["instance_id"] for t in data["tasks"] if not only or t["instance_id"] in only]
    if not ids:
        raise SystemExit(f"no matching tasks in {list_file}")
    name = Path(list_file).stem
    pull_images([t for t in data["tasks"] if t["instance_id"] in ids])

    gold = run_grader(dataset, ids, "gold", f"{name}-gold", workers, timeout)

    noop_file = WORK / f"{name}-noop.jsonl"
    with open(noop_file, "w", encoding="utf-8", newline="\n") as f:
        for i in ids:
            f.write(json.dumps({"instance_id": i, "model_name_or_path": "noop", "model_patch": NOOP_PATCH}) + "\n")
    noop = run_grader(dataset, ids, str(noop_file), f"{name}-noop", workers, timeout)

    results = {}
    for i in ids:
        gold_ok = i in gold.get("resolved_ids", [])
        noop_resolved = i in noop.get("resolved_ids", [])
        noop_ran = i in noop.get("unresolved_ids", []) or noop_resolved
        results[i] = {
            "gold_resolved": gold_ok,
            "unfixed_fails": noop_ran and not noop_resolved,
            "ok": gold_ok and noop_ran and not noop_resolved,
        }

    CHECKS.mkdir(exist_ok=True)
    out = CHECKS / f"{name}.json"
    previous = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    previous.update(results)
    out.write_text(json.dumps(dict(sorted(previous.items())), indent=2) + "\n", encoding="utf-8")

    bad = [i for i, r in results.items() if not r["ok"]]
    print(f"\n{name}: {len(ids) - len(bad)}/{len(ids)} tasks ok")
    for i in bad:
        print(f"  FAIL {i}: {results[i]}")
    return not bad


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("lists", nargs="+", help="task list files in eval/swebench/")
    parser.add_argument("--only", nargs="*", default=[], help="check only these instance ids")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=1800, help="seconds per task")
    parser.add_argument("--native", action="store_true", help="run the grader directly instead of in a container")
    args = parser.parse_args()
    global NATIVE
    NATIVE = args.native
    if not NATIVE:
        ensure_image()
    ok = all([check_list(name, set(args.only), args.workers, args.timeout) for name in args.lists])
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
