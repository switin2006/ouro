"""
Choose the SWE-bench tasks and write them to heldout_mini.json.
Deterministic: the same seed and datasets always give the same list.

The set is 8 tasks from SWE-bench Verified Mini, all from Django 3.1.
Each SWE-bench task needs a Docker image, and tasks from the same project
version share most of it: about 2.2 GB of base system and 1.9 GB of Python
environment, then about 0.15 GB per task. Keeping to one project version
keeps the whole set to about 8 GB of disk (measured).

Tasks listed in excluded.json are left out, with the reason recorded there.

Run with the grader environment (it needs the `datasets` package):
    .venv-eval\\Scripts\\python eval\\swebench\\select_tasks.py
"""
import json
import random
from pathlib import Path

from datasets import load_dataset

HERE = Path(__file__).resolve().parent
VERIFIED = "SWE-bench/SWE-bench_Verified"
MINI = "MariusHobbhahn/swe-bench-verified-mini"
SEED = 20261218
REPO, VERSION = "django/django", "3.1"
HELDOUT_SIZE = 8
EXCLUDED_FILE = HERE / "excluded.json"


def load_excluded():
    if not EXCLUDED_FILE.exists():
        return {}
    return json.loads(EXCLUDED_FILE.read_text(encoding="utf-8"))


def main():
    verified = load_dataset(VERIFIED, split="test")
    mini_ids = set(load_dataset(MINI, split="test")["instance_id"])
    excluded = load_excluded()

    pool = sorted(
        (r for r in verified
         if r["instance_id"] in mini_ids and r["repo"] == REPO and r["version"] == VERSION
         and r["instance_id"] not in excluded),
        key=lambda r: r["instance_id"],
    )
    random.Random(SEED).shuffle(pool)
    chosen = sorted(pool[:HELDOUT_SIZE], key=lambda r: r["instance_id"])
    if len(chosen) != HELDOUT_SIZE:
        raise SystemExit(f"only {len(chosen)} tasks available")

    data = {
        "dataset": VERIFIED,
        "description": (
            f"{HELDOUT_SIZE} SWE-bench Verified Mini tasks from {REPO} {VERSION}, "
            f"graded against SWE-bench Verified, seed {SEED}"
        ),
        "tasks": [
            {
                "instance_id": r["instance_id"],
                "repo": r["repo"],
                "version": r["version"],
                "created_at": r["created_at"],
                "difficulty": r["difficulty"],
                "image": r["image"],
                "problem_statement": r["problem_statement"],
            }
            for r in chosen
        ],
    }
    (HERE / "heldout_mini.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"heldout_mini.json: {len(chosen)} tasks")
    for r in chosen:
        print(f"  {r['instance_id']}  {r['difficulty']}")


if __name__ == "__main__":
    main()
