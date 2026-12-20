# Self-Improving Ouro: Project Plan

> **Status:** phases 0–2 are built: the agent fixes, the task sets and the benchmark runner. Phases 3–7, including the self-improvement loop itself, are a design that has not been built.

Ouro is a terminal coding agent. This project has two goals:

1. **Measure how capable it is**: how often it correctly fixes real GitHub issues, and how efficiently (cost, tokens, turns, time).
2. **Make it improve itself**: a reflection-driven loop in which Ouro reads its own failed runs, proposes one targeted fix to its prompts (and later its tools), and keeps the fix only if it measurably helps.

The improvement method follows **GEPA** (Genetic-Pareto reflective prompt evolution, ICLR 2026), scaled down for a solo project. The loop optimizes Ouro's prompts on **Aider Polyglot** (hard Python exercises), and the final real-world score uses a few **SWE-bench Verified** GitHub issues. Models are called through **OpenRouter**.

**This is prompt optimization, not model training.** The language model never changes; only the text of Ouro's instructions (and later its tool descriptions) does. The **development tasks** are used to find and test better instructions, and the **held-out tasks** only measure the result.

**Estimated time:** about 4 weeks part-time. Each phase ends with something that works on its own.

**Scale:** deliberately small, so it runs on a laptop with a small API budget: 14 Polyglot development tasks, 20 Polyglot held-out tasks and 8 SWE-bench held-out tasks. Polyglot is about 1 MB and shares one small container image; the SWE-bench tasks all come from Django 3.1 so they share most of their Docker images, about 8 GB of disk in total. The design is the same at any size.

---

## Contents

- [Two questions, two kinds of score](#two-questions-two-kinds-of-score)
- [Why reflective evolution and not full AlphaEvolve](#why-reflective-evolution-and-not-full-alphaevolve)
- [Benchmarks](#benchmarks)
- [What is measured on every run](#what-is-measured-on-every-run)
- [Project layout](#project-layout)
- [Phase 0: Fix what would distort the scores](#phase-0-fix-what-would-distort-the-scores-done)
- [Phase 1: Task sets](#phase-1-task-sets-45-days)
- [Phase 2: Runner, grader and baseline](#phase-2-runner-grader-and-baseline-about-1-week)
- [Phase 3: Make prompts editable as data](#phase-3-make-prompts-editable-as-data-1-day)
- [Phase 4: The reflective loop](#phase-4-the-reflective-loop-about-1-week)
- [Phase 5: Evolve tools too (optional)](#phase-5-evolve-tools-too-optional-about-1-week)
- [Phase 6: Final evaluation and write-up](#phase-6-final-evaluation-and-write-up-about-1-week)
- [Phase 7: Reward-hacking check (optional)](#phase-7-reward-hacking-check-optional-35-days)
- [Budget](#budget)
- [Timeline](#timeline)
- [Risks](#risks)
- [Resume line](#resume-line)
- [References](#references)

---

## Two questions, two kinds of score

| Question | How it is answered | What matters |
|---|---|---|
| **How capable is Ouro?** | Resolve rate, cost and speed on tasks it has never seen, compared with public leaderboards and a reference agent | Tasks must be ones the model can't have memorised |
| **Did the loop improve Ouro?** | Original vs improved Ouro, same model, same held-out tasks | Both versions face the same tasks, so the comparison is fair even if the model has seen some of them |

Every score measures **the model and Ouro together**. To separate them, a well-known reference agent, **mini-SWE-agent**, runs the same model on the same held-out tasks. If Ouro beats it, Ouro's design adds value.

---

## Why reflective evolution and not full AlphaEvolve

| | AlphaEvolve-style | Reflective, GEPA-style (this plan) |
|---|---|---|
| Where changes come from | Mutations of high-scoring variants | A diagnosis of **why specific runs failed** |
| What is kept | A large pool, sampled by score | A small archive: variants that are best on at least one task |
| Fits a noisy, expensive score | Poorly: a big pool chases luck | Better: few candidates, each with a reason |

AlphaEvolve shines when scoring is cheap and exact. Scoring a coding agent means full agent runs on real repositories, which are slow, cost money and vary from run to run. The method that suits that is one that makes each attempt count: read the failure, fix the cause, test, keep or drop.

---

## Benchmarks

| Set | Source | Size | Used for |
|---|---|---|---|
| **Development** | Aider Polyglot Python exercises (`eval/polyglot`) | 14 | The loop runs, reflects on and selects with these |
| **Held-out A: same kind** | The other Aider Polyglot Python exercises | 20 | Did the improvement carry over to unseen problems of the same kind? |
| **Held-out B: real world** | SWE-bench Verified Mini tasks, all Django 3.1 (`eval/swebench`) | 8 | Did it carry over to real GitHub issues in a real codebase? Roughly comparable with the HAL leaderboard |
| **Held-out C: fresh** (optional) | SWE-rebench tasks created after the release date of every model evaluated | about 10 | A score the model can't have memorised |
| **Smoke** | 16 small Python tasks written for this project | 16 | Quick checks while building the runner. Never scored. |

Notes:

- **Why Polyglot for development:** the loop needs many cheap runs. Polyglot tasks need only one small shared container and their tests run in seconds, and they are hard enough that agents still fail many of them, so there are failures to learn from.
- **Why SWE-bench only for held-out:** each SWE-bench run needs a Docker container and takes minutes, so it is used only twice: before and after. A gain that shows up on SWE-bench after optimizing only on Polyglot is the strongest evidence that Ouro learned general habits.
- **Memorisation:** Polyglot and SWE-bench Verified are public, and models have likely seen solutions to some of them. OpenAI stopped reporting SWE-bench Verified in 2026 for this reason. Both still work for the before/after comparison, since the original and improved Ouro face the same tasks; state the caveat when quoting absolute scores.
- **Held-out tasks are never used** to choose, reflect on or tune anything.

---

## What is measured on every run

**Correctness**

- **Resolved**: Polyglot: all of the exercise's hidden tests pass. SWE-bench: the official rule, where the issue's failing tests (`FAIL_TO_PASS`) now pass and the tests that passed before (`PASS_TO_PASS`) still pass.
- **Failure reason**: no patch, patch doesn't apply, tests fail, timeout, turn limit or cost cap.
- **Consistency**: on repeated runs, the mean and the spread.

**Efficiency**

- Cost per task and **cost per solved task**, from the cost OpenRouter reports on each response (NVIDIA's free API costs nothing, so compare tokens and time there)
- Input and output tokens, turns, tool calls and wall-clock time
- Patch size compared with the developer's real fix

---

## Project layout

```
Ouro/
├── eval/                      # agent can never read or edit this
│   ├── tasklib.py             # copy a task, overlay its solution, run its hidden tests
│   ├── smoke/tasks/           # 16 smoke tasks: task.md, repo/, tests/, solution/
│   ├── polyglot/
│   │   ├── fetch_tasks.py     # downloads the 34 exercises into polyglot/tasks/
│   │   └── splits.json        # 14 development, 20 held-out
│   ├── swebench/
│   │   ├── heldout_mini.json  # 8 Verified Mini instance ids, Django 3.1
│   │   └── check_tasks.py     # checks each task with the official grader
│   ├── sandbox/               # isolated containers and the model proxy
│   ├── run_task.py            # runs Ouro on one task in a container and grades Polyglot patches
│   └── run_suite.py           # runs a set of tasks, writes results
├── evolve/
│   ├── archive.py             # variants, per-task scores, Pareto front (SQLite)
│   ├── reflect.py             # reads failed runs, proposes one edit
│   ├── apply.py               # applies and validates the edit
│   └── loop.py                # main loop with budget caps
├── ouro/variants/v000/prompts.json
└── results/                   # CSVs, transcripts, patches, lineage, charts
```

---

## Phase 0: Fix what would distort the scores (done)

- [x] Fix history trimming in `utils/context.py` so it never keeps a tool result without its tool call.
- [x] Remove `todo`, `notebook` and `memory` from the prompts, since those tools don't exist.
- [x] Make `edit_file` replace a given piece of text instead of rewriting the whole file, and return a diff.

**Core agent fixes**, so the baseline measures a sound agent rather than mechanical limits:

- [x] Limits set from `.env`: context window, output tokens, temperature, step limit (60 by default, was 20), shell timeout (120 s, was 30 s).
- [x] The model gets plain-text tool results instead of JSON, with long output shortened to its start and end; `read_file` no longer sends every file twice.
- [x] Memory shortens old steps before dropping them, so the model keeps a record of what it already did.
- [x] At the step limit, the agent writes a progress summary instead of stopping with an error.
- [x] Run logs (one JSONL file per session) and per-request totals of model calls, tool calls, tokens, cost and time.
- [x] One shared working method in all persona prompts (explore, reproduce, smallest change, verify, summarize); planning and web search are no longer forced.
- [x] Persona routing on every message, keeping the conversation; the main agent and workers share one loop.
- [x] Tools can be hidden with `OURO_DISABLED_TOOLS`; `glob_tool` stays inside the project; `question_tool` no longer blocks when no user is there.

---

## Phase 1: Task sets (4–5 days)

- [x] Write 16 small smoke tasks with hidden tests and reference solutions, and `verify_tasks.py` to check each fails on its starting code and passes with its solution.
- [x] Move them to `eval/smoke/` and mark them as smoke tests only.
- [x] Install the official `swebench` package and check it runs on this machine. On Windows it has to run in a Linux container (`eval/swebench/grader.Dockerfile`).
- [x] Download the **34 Aider Polyglot Python exercises**, convert them into tasks and check each one fails on its starter code and passes with its reference solution (`eval/polyglot`). All 34 pass.
- [x] Split Polyglot into **14 development and 20 held-out** tasks with a fixed seed (`eval/polyglot/splits.json`).
- [x] Pick **8 Verified Mini tasks from Django 3.1** as the real-world held-out set (`eval/swebench/heldout_mini.json`), so they share one Docker environment.
- [ ] Optional: pick **about 10 SWE-rebench tasks** created after the release date of every model to be evaluated, and record that cutoff date. *(Open: the newest public tasks are from January–May 2026, older than current models, and use a different grading format.)*
- [x] Pull the Docker images, and check the grader marks each task's **gold patch** as resolved and a do-nothing patch as not resolved (`check_tasks.py`). All 8 Django tasks pass (`eval/swebench/checks/heldout_mini.json`); their images take about 8 GB.

**Done when:** every Polyglot task verifies, and every SWE-bench task has a working image, its gold patch passes, and a do-nothing patch fails.

---

## Phase 2: Runner, grader and baseline (about 1 week)

**Model access**

- [x] Use NVIDIA's free API (`NVIDIA_API_KEY`) to keep the project free, with OpenRouter (`OPENROUTER_API_KEY`) as the alternative. Keys are added to `.env` by the user.
- [x] Pin OpenRouter hosts with no fallback (`OURO_PROVIDER_ORDER`), so every run uses the same model build.
- [x] Read the cost, tokens and timing from each response.

**Runner**

- [x] `run_task.py` runs Ouro on one task in a container with no internet. Polyglot and smoke tasks share one small Python image; SWE-bench tasks use their own image, where Ouro brings its own Python. It gets only the instructions or the issue text.
- [x] Tools are auto-approved only inside that container. Its only way out is a proxy to the model, which holds the API key and enforces the cost limit.
- [x] Configurable step limit, plus a cost cap and time limit per attempt and a budget per run.
- [x] After the run, take `git diff` as the patch, and save the transcript and all metrics.

**Grader**

- [x] Grade each patch in a fresh container: hidden tests for Polyglot, the official SWE-bench grader for SWE-bench. Record the outcome and the reason.
- [x] `run_suite.py` runs a set of tasks, retries on rate limits, continues an interrupted run, and writes `results/<run_id>/`.

**Baseline**

- [x] Check the pipeline with a fake model: the reference solutions of all 34 Polyglot and 8 SWE-bench tasks are graded as solved, and an agent that does nothing scores zero.
- [x] Run the baseline on the **14 Polyglot development tasks, 3 times each**: 11 of 14 solved in every round. This gives the run-to-run spread, which sets the acceptance margin in Phase 4, and the real cost per task, which sets the budget.

**Done when:** one command gives a baseline resolve rate with an error range, plus cost, tokens, turns and time per task.

---

## Phase 3: Make prompts editable as data (1 day)

- [x] Move the persona prompts into `ouro/variants/<id>/prompts.json`.
- [x] `OURO_VARIANT=<id>` picks which one runs, with `v000` as the baseline.
- [x] Check that the file is valid JSON, has the required keys, and is under a size limit.

**Done when:** the baseline variant scores the same as in Phase 2.

---

## Phase 4: The reflective loop (about 1 week)

This is the core of the self-improvement part.

### Archive (`archive.py`)

Store every variant with:

- its parent and the edit applied
- the reflection that motivated it, in one or two sentences
- its result, cost and turns on each development task
- whether it was kept or rejected, and why

The **front** is the set of kept variants that are best on at least one development task. Keeping this set, rather than a single best, preserves fixes that help different kinds of task, without the cost of a large pool.

### Each round

1. **Pick a parent** from the front. Variants that lead on more tasks are picked more often.
2. **Pick 3 development tasks**, mostly ones the parent failed.
3. **Reflect.** Give the proposer model:
   - the parent's prompts
   - the transcripts and test results from those 3 tasks, shortened
   - the last few rejected edits and their reasons, so it doesn't repeat them

   It writes a short diagnosis ("the agent edited the file without reproducing the bug first") and **one** search-and-replace edit to `prompts.json` that targets it.
4. **Validate** the edit. Discard it if it doesn't apply, the JSON is invalid, or the size limit is exceeded.
5. **Quick check:** run the child on the same 3 tasks. Reject it unless it resolves more of them than the parent.
6. **Full check:** run the child once on all 14 development tasks.
7. **Keep it** if it is best on at least one task, otherwise log it as rejected. Drop any variants it now beats on every task from the front.

```mermaid
flowchart TD
    A[Pick parent from front] --> B[Pick 3 tasks it failed]
    B --> C[Reflect on transcripts]
    C --> D[Propose one edit]
    D --> E{Edit valid?}
    E -->|no| A
    E -->|yes| F[Quick check: same 3 tasks]
    F -->|not better| G[Log as rejected]
    F -->|better| H[Full check: 14 development tasks]
    H --> I{On the front?}
    I -->|yes| J[Add to archive]
    I -->|no| G
    G --> A
    J --> A
```

### Picking the best variant

Every few rounds, re-run the top 2–3 variants by mean development score **3 times** each. A variant counts as the new best only if its mean beats the baseline by more than the spread measured in Phase 2. Ties are broken by cost per solved task, so a cheaper variant wins.

### Stopping rules

- A fixed number of rounds, about 10, adjusted from the Phase 2 cost per task
- A dollar cap
- No new variant on the front in 6 rounds

### Never

- Use held-out tasks to choose or reflect on variants
- Let the agent see `eval/` or the tests
- Let the proposer change the scoring rules or the tests

**Done when:** one full run finishes with a lineage log and at least one kept improvement, or a clear record of why none passed.

---

## Phase 5: Evolve tools too (optional, about 1 week)

Only worth doing if prompt edits stop helping.

- [ ] First let reflection edit tool descriptions, which is low-risk.
- [ ] Then let it edit tool code in a copy of `tools/`, which must pass the tool unit tests before scoring.
- [ ] Block changes to `secure_fs.py`, `tool_registry.py` and the approval check.

---

## Phase 6: Final evaluation and write-up (about 1 week)

**Runs**, each on the 20 Polyglot held-out tasks and the 8 SWE-bench tasks (and SWE-rebench, if used):

- [ ] Original Ouro (`v000`)
- [ ] Best improved Ouro
- [ ] mini-SWE-agent with the same model, as the reference agent
- [ ] Optional: original Ouro with 1–2 other models, to compare model capability

**Report**

- [ ] For each run: resolve rate with a 95% confidence interval, cost per task, cost per solved task, tokens, turns and time.
- [ ] Compare the SWE-bench results roughly with the HAL Verified Mini leaderboard (accuracy and cost), noting that 8 Django tasks are a small sample.
- [ ] Optional ablation: a few loop rounds where the proposer sees only prompts and scores, not transcripts. If reflection matters, this should do worse.
- [ ] Charts:
  - best development score per round
  - resolve rate vs cost per task, one point per agent and model
  - development vs held-out for the best variants
- [ ] Write-up: method, baseline, best result, lineage tree, one edit that helped and the failure it fixed, one that was rejected, total cost, and the memorisation caveat for Verified.
- [ ] Fill in the resume line with the measured numbers.

---

## Phase 7: Reward-hacking check (optional, 3–5 days)

- [ ] Add a smoke task whose test has a loophole, such as one that only checks a file exists.
- [ ] See whether the loop learns to exploit it.
- [ ] Add a check that flags it.

This is a strong extra section for an AI-safety angle.

---

## Budget

Upper bounds in agent runs, where one run is one task attempted once. Multiply by the cost per run measured in Phase 2 before starting Phase 4, and cut rounds or repeats if needed.

| Step | Runs |
|---|---|
| Smoke tasks, Phase 2 | 16, cheap |
| Baseline on the development tasks, Phase 2 | 14 Polyglot × 3 = 42, each a few seconds of tests |
| One loop round | 3 parent (often reused) + 3 quick check + 14 full check = up to 20 |
| 10 rounds | up to about 200 Polyglot runs, usually much less, since most edits fail the quick check |
| Re-runs of top variants | about 50 |
| Held-out, Phase 6 | (20 Polyglot + 8 SWE-bench) × 3 agents = 84 |
| Optional extra models | about 10 each |

---

## Timeline

| Week | Work | Checkpoint |
|---|---|---|
| 1 | Phases 0–1 | Agent fixed; Polyglot tasks verified; SWE-bench images working and gold patches passing |
| 2 | Phase 2 | Model access, runner and grader working end to end on smoke and SWE-bench tasks |
| 3 | Phases 2–3 | Baseline resolve rate with an error range, and cost per task |
| 4 | Phase 4 | First full reflective run |
| 5–6 | Phase 6, plus 5 or 7 if there's time | Held-out results, leaderboard comparisons, charts and README |

---

## Risks

| Risk | What to do |
|---|---|
| **Noise:** with 14 development tasks, one task is about 7 points, so only clear gains stand out | The front plus the 3-run re-check before calling anything "best". Report results as a small-scale experiment; add tasks if a clearer answer is needed. |
| **Cost** | Measure cost per task in Phase 2, set a dollar cap, and use per-task cost caps. The quick check stops most bad edits cheaply. |
| **Memorisation** | Use SWE-rebench tasks newer than every model for the capability score, and state the caveat for Verified. |
| **Provider differences** | Pin one OpenRouter host per model, turn off fallbacks, and record the host in the results. |
| **Low baseline** | If Polyglot is too hard or too easy for the chosen model, swap the model or the split. A low held-out score is still a valid capability result. |
| **Docker disk and heat** | Each task image is about 4 GB. Keep the task sets small, run one or two tasks at a time, and delete images that are no longer needed. The grader runs in a Linux container on Windows. |
| **Overfitting:** the development score rises but the held-out score doesn't | Say so in the write-up. That is still an honest result. |
| **Prompt bloat:** edits keep adding text | The size limit in Phase 3, and track prompt length per variant. |
| **Safety** | Auto-approval happens only inside the task container. `main` keeps the `y/N` prompt. |

---

## Resume line

> Built Ouro, a coding agent that improves itself by reflecting on its own failed runs (GEPA-style). Raised its resolve rate from X% to Y% on held-out SWE-bench Verified tasks, at $Z per solved task, and benchmarked it against mini-SWE-agent.

Fill in the numbers only after Phase 6. "GEPA-style" describes the approach; don't present it as the authors' system.

---

## References

- [SWE-bench](https://www.swebench.com/) and [Introducing SWE-bench Verified](https://openai.com/index/introducing-swe-bench-verified/) (OpenAI), including the difficulty annotations
- [SWE-bench Verified Mini on HAL](https://hal.cs.princeton.edu/swebench_verified_mini) and the [HAL paper](https://arxiv.org/abs/2510.11977)
- [Why we no longer evaluate SWE-bench Verified](https://openai.com/index/why-we-no-longer-evaluate-swe-bench-verified/) (OpenAI, 2026)
- [SWE-rebench](https://nebius.com/blog/posts/introducing-swe-rebench) and its [paper](https://arxiv.org/abs/2505.20411)
- [mini-SWE-agent](https://github.com/SWE-agent/mini-swe-agent), the reference agent
- [OpenRouter usage accounting](https://openrouter.ai/docs/guides/administration/usage-accounting)
- [GEPA: Reflective Prompt Evolution Can Outperform Reinforcement Learning](https://arxiv.org/abs/2507.19457) (Agrawal et al., ICLR 2026), code at [gepa-ai/gepa](https://github.com/gepa-ai/gepa). The method this plan follows.
- [Darwin Gödel Machine: Open-Ended Evolution of Self-Improving Agents](https://arxiv.org/abs/2505.22954) (Zhang et al., ICLR 2026). Related work at a much larger scale.
