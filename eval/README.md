# Evaluating Ouro

`run_suite.py` lets Ouro attempt a set of tasks by itself, grades every attempt and reports the score, cost, tokens and time.

| Set | Tasks | Graded by |
|---|---|---|
| `smoke` | 16 small tasks, for testing the runner only | hidden pytest tests |
| `polyglot-dev` | 14 Aider Polyglot exercises the improvement loop may use | hidden pytest tests |
| `polyglot-heldout` | 20 Polyglot exercises kept for the final score | hidden pytest tests |
| `swebench` | 8 real Django issues kept for the final score | the official SWE-bench grader |

## Running it

Docker must be running, and `.env` needs `NVIDIA_API_KEY` (free) or `OPENROUTER_API_KEY`.

```bash
python eval/polyglot/fetch_tasks.py                                  # once
python eval/run_suite.py smoke --fake oracle                         # test the pipeline, no key or cost
python eval/run_suite.py polyglot-dev --repeat 3 --budget 2     # a baseline
python eval/run_suite.py polyglot-dev --run-id my-run           # reuse a --run-id to continue a run
```

Results go to `results/<run id>/` (not committed): `results.csv`, `summary.json`, and a folder per attempt with the full run log, the patch and the test output.

By default a try may make 40 model calls (60 for SWE-bench), and an attempt may run for 15 minutes and cost $0.10, and a whole run stops at $1. A limit is checked between model calls, so the last call can go slightly over.

**NVIDIA's free API** has no cost, so only the step and time limits matter. The runner keeps under its limit of about 40 requests a minute.

**OpenRouter's free models** (ids ending in `:free`) allow 50 requests a day on an account without credit. The runner spaces requests out, only starts an attempt when enough requests are left to finish it, and stops cleanly otherwise. Run the same `--run-id` again the next day to continue. Use `--max-turns 20`.

## Watching what Ouro does

```bash
ouro-logs                             # list recent runs
ouro-logs latest --follow             # watch the current attempt live
ouro-logs wordy --patch --tests       # one task: steps, changes and hidden test output
```

## How an attempt works

1. Ouro starts in a fresh container that holds only its own code and the task. The tests and reference solutions are never in it.
2. Tool calls are approved automatically, but only inside that container. It has no internet access, so solutions can't be looked up.
3. Its only way out is a small proxy to the model. The proxy holds the API key, so commands Ouro runs never see it, and it enforces the cost limit.
4. Whatever Ouro changed is saved as a patch. The patch is applied to a clean copy of the code in another container and the hidden tests run there.

5. Polyglot and smoke tasks get a **second try**, as in Aider's own benchmark: if the first fails, Ouro sees the failed tests once and can fix its code. Many exercises expect details their instructions don't mention. The report also gives the first-try rate. SWE-bench tasks get one try.

Tools that make no sense here are turned off: web search, fetching URLs, asking the user, spawning workers and `code_exec`.

## Outcomes

`solved`, `tests_failed`, `no_patch`, `step_limit`, `timeout` and `cost_cap` count towards the score. An attempt that hits a limit still counts as solved if its patch passes. `model_error` (the provider failed), `crashed` and `grader_error` say nothing about the agent: they are not counted and are retried when the run continues.
