# SWE-bench tasks

8 real GitHub issues from SWE-bench Verified Mini, all from Django 3.1, graded by the official SWE-bench grader.

Why only Django 3.1: each SWE-bench task needs a Docker image, and tasks from the same project version share most of it (about 2.2 GB of base system and 1.9 GB of Python environment, then about 0.15 GB per task). One version keeps the whole set to about 8 GB of disk (measured) instead of about 4 GB per task.

| File | What |
|---|---|
| `heldout_mini.json` | The 8 tasks, with difficulty labels and image names |
| `excluded.json` | Tasks the grader can't judge reliably, with the reason (left out of the selection) |
| `checks/*.json` | Result of `check_tasks.py` for each task: all 8 pass |

## Files

- `select_tasks.py`: picks the tasks. Deterministic: the same seed always gives the same list. Needs the `datasets` package (`.venv-eval`).
- `check_tasks.py`: checks every task with the official grader. With the real fix (gold patch) it must be resolved; with a patch that changes nothing relevant it must not be. Needs Docker.
- `grader.Dockerfile`: the grader runs in a Linux container, because on Windows it writes scripts with CRLF line endings and the wrong text encoding, which breaks them. `check_tasks.py` builds this image on first use. Pass `--native` to run the grader directly on Linux.

## Running the checks

```bash
python eval/swebench/check_tasks.py heldout_mini.json --workers 1
python eval/swebench/check_tasks.py heldout_mini.json --only django__django-11951
```

Grader logs go to `eval/swebench/.grader/`, which is not committed. Images are downloaded on first use; remove them with `docker image rm` when you no longer need them.
