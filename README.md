<div align="center">

<img src="assets/ouro.svg" alt="Ouro icon: a golden snake forming a loop around a terminal prompt" width="140">

```
   ___    _   _   ____     ___
  / _ \  | | | | |  _ \   / _ \
 | | | | | | | | | |_) | | | | |
 | |_| | | |_| | |  _ <  | |_| |
  \___/   \___/  |_| \_\  \___/
```

### A terminal coding agent with its own benchmark

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)
[![Inference](https://img.shields.io/badge/Inference-OpenAI--compatible-FF6B00?style=flat-square)](#configuration)
[![Tests](https://img.shields.io/github/actions/workflow/status/switin2006/CodeCopilot/tests.yml?branch=main&style=flat-square&label=tests)](https://github.com/switin2006/CodeCopilot/actions/workflows/tests.yml)

**[Quick start](#quick-start)** · **[Tools](#tools)** · **[How it works](#how-it-works)** · **[Safety](#safety)** · **[Benchmark](#benchmark)**

</div>

---

**Ouro** is an autonomous coding agent that runs in your terminal. It plans work, reads and edits files, runs code, searches the web and hands sub-tasks to worker agents, using 13 native function-calling tools. Every file write, shell command and code run waits for your approval.

It also comes with a **benchmark runner** that lets Ouro solve public coding problems by itself in an isolated container, grades the results, and records cost, tokens and every step. See [Benchmark](#benchmark).

> **Why "Ouro"?** It's short for *ouroboros*, the snake that eats its own tail: a loop that feeds on its own output.

---

## Quick start

**You need:** Python 3.10+ and an API key from one of these:
- [NVIDIA](https://build.nvidia.com): free, about 40 requests a minute, a smaller choice of models.
- [OpenRouter](https://openrouter.ai/keys): hundreds of models, mostly paid, and every response reports its cost.

**1. Install**

```bash
pip install git+https://github.com/switin2006/CodeCopilot.git
```

**2. Add your API key.** Create a file named `.env` in a folder named `.ouro` in your home directory (`~/.ouro/.env`, or `C:\Users\you\.ouro\.env` on Windows). Ouro tells you the exact place if the key is missing.

```dotenv
NVIDIA_API_KEY="nvapi-..."
# NVIDIA_MODEL="nvidia/nemotron-3.5-super-vl-120b-a12b"   # the default

# or, with NVIDIA_API_KEY left out:
# OPENROUTER_API_KEY="sk-or-..."
```

[.env.example](.env.example) lists every other setting, including how to use a custom OpenAI-compatible endpoint such as a local model server.

**3. Run it** in the folder you want to work on:

```bash
ouro                                  # work on the current folder
ouro --workdir path/to/other/project  # work on another folder
ouro --persona coder                  # skip auto-routing
```

<details>
<summary>Run it from a copy of the repository instead</summary>

```bash
git clone https://github.com/switin2006/CodeCopilot.git ouro
cd ouro
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
python cli.py
```

Here the `.env` file goes in the repository folder. On Windows, `ouro.bat` starts this copy from any folder.

</details>

---

## Example session

A real session: Ouro finds two bugs in a small shopping cart, asks before each change and command, and checks its fix with the tests. It took 24 seconds with a free model.

<div align="center">
<img src="assets/session.png" alt="Ouro in the terminal: it reads the files, runs the failing tests, shows the fix as a diff after approval, reruns the tests and explains the two bugs" width="720">
</div>

---

## Tools

| | Tool | What it does | Asks first |
|---|---|---|:---:|
| 📂 | `list_files` | List a folder | |
| 🔍 | `glob_tool` | Find files by pattern, such as `**/*.py` | |
| 🔎 | `grep_tool` | Regex search across files | |
| 📖 | `read_file` | Read a file with line numbers, in chunks | |
| ✍️ | `write_file` | Create or overwrite a file | ✅ |
| 🔧 | `edit_file` | Replace an exact piece of text and show the diff | ✅ |
| ⚡ | `bash_tool` | Run a shell command | ✅ |
| 🐍 | `code_exec` | Run a Python snippet | ✅ |
| 🌐 | `web_search` | Instant answers from DuckDuckGo (limited coverage) | |
| 🌍 | `fetch_url` | Fetch a page and extract its text | |
| 🗺️ | `plan` | Create and track a step-by-step plan | |
| ❓ | `question_tool` | Ask you a clarifying question | |
| 🤖 | `spawn_agent` | Hand a sub-task to an isolated worker agent | |

Tools are loaded automatically: drop a function decorated with `@tool` into `ouro/tools/` and it appears on the next start.

---

## How it works

### The agent loop

```mermaid
flowchart TD
    A[User prompt] --> B[Add to memory]
    B --> C[Call the model with all tools]
    C --> D{Tool calls?}
    D -->|yes| E[Ask approval if needed, then run tools in parallel]
    E --> G[Plain-text results, long output shortened]
    G --> B
    D -->|no| F[Final answer + usage line]
```

- The loop ends when the model replies without tool calls.
- **Step limit:** the main agent gets 60 model calls per request and workers 30 (both configurable). At the limit, Ouro asks the model for a summary of what it did and what is left, instead of stopping silently.
- **Readable tool output:** tools return JSON for the terminal display, but the model gets plain text. Output longer than 12,000 characters keeps its start and end, with a note on what was cut.
- **Memory:** your latest request is always kept, and a tool call is never separated from its result. When the window fills up, older steps are shortened first (their output becomes a one-line note), and only then dropped.
- **Usage:** after each answer, a line shows model calls, tool calls, tokens, cost (when the provider reports it) and time.
- **Run logs:** every session writes a JSONL file to `runs/`, next to your `.env` file, with each model call and tool call, so you can see exactly what happened. Set `OURO_RUN_LOG_DIR=off` to turn this off. `ouro-logs` lists them; `ouro-logs latest --follow` shows messages, tool calls and outputs live.

### Workers

```mermaid
flowchart LR
    O[Main agent] -->|task + context| S[spawn_agent]
    S --> W1[Worker: coder]
    S --> W2[Worker: debugger]
    S --> W3[Worker: default]
    W1 -->|result| O
    W2 -->|result| O
    W3 -->|result| O
```

- Workers run the **same loop** as the main agent, with fresh memory and only the `context` the main agent passes them.
- Workers have every tool except `spawn_agent`, so they **can't spawn more workers**.
- Up to 4 tool calls, including workers, run **in parallel**.
- A worker's tool calls go through the **same approval check** as the main agent's.

### Personas

| Persona | Best for | Focus |
|---|---|---|
| **coder** | Building features and refactoring | Matches project conventions, updates and runs tests |
| **debugger** | Fixing bugs and tracing failures | Evidence first: reproduce, fix the root cause, verify |
| **default** | Questions and research | Reads the code or looks things up, then summarizes |

All personas share one working method: explore before changing anything, reproduce bugs, make the smallest change, verify with tests, and finish with a short summary. Each persona adds a short focus section on top.

By default every message is routed to a persona by a small classifier call, with a keyword fallback if that fails. Switching persona keeps the conversation. Use `--persona` to choose one yourself.

---

## Safety

- **Approval gate.** `write_file`, `edit_file`, `bash_tool` and `code_exec` show the full call and ask `y/N` before running, for the main agent and workers alike. Pressing Enter means **no**. Answering `a` always allows it until you close Ouro: all file changes, or that exact command and no other.
- **Undo.** `/undo` takes back the file changes of the last request, and leaves alone any file that was changed again since. It covers Ouro's file tools, not what a shell command changes.
- **Approved commands are not sandboxed.** A shell command or Python snippet you approve can do anything your account can, so read it first.
- **Path sandbox.** File tools, including `glob_tool`, only work inside the project folder and reject `..` and symlink escapes.
- **Protected files.** `.env`, `.git/`, `id_rsa`, `node_modules/` and other hidden files are blocked for reading, searching and writing.
- **No runaway agents.** Turn limits, and workers can't spawn workers.

---

## Benchmark

| Set | What | Size |
|---|---|---|
| Polyglot development | Hard Python exercises from Aider's Polyglot benchmark | 14 |
| Polyglot held-out | More of the same, never used for tuning | 20 |
| SWE-bench | Real Django bugs, graded by the official SWE-bench grader | 8 |

Each attempt runs in a container without internet access, hidden tests or solutions, and is graded in a fresh one. How to run it: **[eval/README.md](eval/README.md)**.

### Results

With `nemotron-3.5-super-vl-120b`, a free model on NVIDIA:

| Test | Solved |
|---|---|
| **SWE-bench Verified Mini**, 8 real Django bugs | **6 of 8** |
| **Aider Polyglot**, 14 hard Python exercises | **11 of 14** |

**Django:** the fixes were checked with the official SWE-bench grader, and took 19 model calls and about 90 seconds each on average, with one try per bug. Fixed: `9296`, `11951`, `12143`, `12155`, `12276`, `12713`. Not fixed: `11848`, `12325`.

**Polyglot:** each exercise was run three times, and the same 11 were solved every time, with 13 model calls on average. As in Aider's own benchmark, Ouro sees which tests failed and gets a second try; without that it solved 2 to 3 of 14. Not solved: `dot-dsl`, `go-counting`, `wordy`.

**How to read this:** these are small sets, and the Django bugs were run only once, so another run could differ by one or two. Both benchmarks are public, so a model may have seen some of the solutions during its training. The 20 held-out Polyglot exercises have not been run yet.

### Idea for later: self-improvement

The runner was built so that Ouro could optimize its own instructions: read its failed runs, change one thing in its prompts, and keep the change only if the score goes up. **That loop is designed but not built.** The design is in **[docs/self-improvement-plan.md](docs/self-improvement-plan.md)**.

---

## CLI commands

| Command | Action |
|---|---|
| `/help` | Show all commands |
| `/tools` | List loaded tools |
| `/undo` | Take back the file changes of the last request |
| `/approvals` | Show what you always allow; `/approvals clear` resets it |
| `/clear` | Clear the conversation |
| `/persona <name>` | Switch to `coder`, `debugger` or `default` |
| `/cwd` | Show the working folder |
| `exit` / `quit` | Quit |

---

## Configuration

Settings live in `ouro/utils/config.py`. Set these in `.env` to override them:

| Variable | Default | Purpose |
|---|---|---|
| `NVIDIA_API_KEY` | — | API key for NVIDIA's free API; used whenever it is set |
| `NVIDIA_MODEL` | `nvidia/nemotron-3.5-super-vl-120b-a12b` | Model on NVIDIA |
| `OPENROUTER_API_KEY` | — | API key for OpenRouter; used when no NVIDIA key is set |
| `OPENROUTER_MODEL` | `deepseek/deepseek-v4.1-flash` | Model on OpenRouter; ids contain a `/` |
| `OURO_PROVIDER_ORDER` | — | OpenRouter hosts to use, in order, with no fallback, e.g. `deepinfra,together` |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` | — | A custom OpenAI-compatible endpoint, used only when no NVIDIA or OpenRouter key is set |
| `MODEL_ID` | — | Model for the custom endpoint |
| `ROUTER_MODEL` | same as the main model | Persona classifier model |
| `OURO_CONTEXT_LIMIT` | `64000` | The model's context window, in tokens |
| `OURO_MAX_OUTPUT_TOKENS` | `8192` | Longest reply per model call |
| `OURO_TEMPERATURE` | `0.1` | Sampling temperature |
| `OURO_MAX_TURNS` | `60` | Model calls per request (main agent) |
| `OURO_WORKER_MAX_TURNS` | `30` | Model calls per task (workers) |
| `OURO_MAX_TOOL_OUTPUT` | `12000` | Longest tool output the model sees, in characters |
| `OURO_BASH_TIMEOUT_MS` | `120000` | Default timeout for shell commands |
| `OURO_DISABLED_TOOLS` | — | Comma-separated tools to hide, e.g. `web_search,fetch_url` |
| `OURO_VARIANT` | `v000` | Prompt version to use, a folder in `variants/` |
| `OURO_RUN_LOG_DIR` | `runs/` next to the `.env` file | Where run logs go; `off` turns them off |

Parallel tool calls (4) are set in code.

---

## Project structure

```
├── ouro/                   # The agent, installable with pip
│   ├── cli.py              # Terminal UI and approval prompt
│   ├── session.py          # /undo and "always allow"
│   ├── main.py             # Main agent
│   ├── viewlog.py          # Shows run logs: messages, tool calls, outputs
│   ├── tool_registry.py    # Loads tools, runs them, checks approval
│   ├── agents/             # Agent loop, workers and persona router
│   ├── tools/              # 13 tools, loaded automatically
│   ├── utils/              # Settings, memory, prompts, run logs, path sandbox
│   └── variants/           # Prompt versions as JSON; v000 is the original
├── eval/                   # Benchmark tasks, isolated runner and grading (see eval/README.md)
├── tests/                  # pytest suite, run on GitHub for Windows and Linux
├── docs/                   # Design of the self-improvement loop
└── cli.py, viewlog.py      # Start Ouro from a copy of the repository
```

---

## Development

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The tests use a fake model, so they need no API key or network.

To set up and check the tasks in `eval/` (each must fail on its starting code and pass with its reference solution):

```bash
python eval/smoke/verify_tasks.py
python eval/polyglot/fetch_tasks.py
python eval/polyglot/verify_tasks.py
```

---

## Troubleshooting

**`401 Unauthorized`:** check that the right key for your backend is in `.env` and that no old `OPENAI_API_KEY` system variable is overriding it. Restart after editing `.env`.

**`Model ... is not available`:** the key can't use that `MODEL_ID`. Ask the provider which models your key can use and set one in `.env`.

**`needs payment or credit`:** the provider wants credit on the account before it answers (HTTP 402).

**`429 queue_exceeded`:** the provider's free tier is busy. Wait 30 seconds and retry, or set a smaller `MODEL_ID`.

---

## License

MIT. See [LICENSE](LICENSE).
