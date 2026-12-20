<div align="center">

<img src="assets/ouro.svg" alt="Ouro icon: a golden snake forming a loop around a terminal prompt" width="150">

# Ouro

**A terminal coding agent that fixes real bugs, and proves it on public benchmarks.**

[![Tests](https://img.shields.io/github/actions/workflow/status/switin2006/CodeCopilot/tests.yml?branch=main&style=flat-square&label=tests&color=E8891C)](https://github.com/switin2006/CodeCopilot/actions/workflows/tests.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-E8891C?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Platforms](https://img.shields.io/badge/runs_on-Windows_%7C_Linux-E8891C?style=flat-square)](.github/workflows/tests.yml)
[![License](https://img.shields.io/badge/license-MIT-E8891C?style=flat-square)](LICENSE)

| **6 of 8** | **11 of 14** | **Free** |
|:---:|:---:|:---:|
| real Django bugs fixed<br><sub>SWE-bench Verified Mini</sub> | hard Python exercises solved<br><sub>Aider Polyglot</sub> | to run with a free model<br><sub>Nemotron 120B on NVIDIA</sub> |

[Quick start](#quick-start) · [What it does](#what-it-does) · [How it works](#how-it-works) · [Benchmark](#benchmark) · [Safety](#safety) · [Docs](#docs)

</div>

---

Tell Ouro what's wrong, in plain words. It reads your code, runs your tests, fixes the problem and checks its own work. You approve every change.

<div align="center">
<img src="assets/session.png" alt="Ouro in the terminal: it reads the files, runs the failing tests, shows the fix as a diff after approval, reruns the tests and explains the two bugs" width="720">

<sub>A real session: two bugs found and fixed in 26 seconds with a free model.</sub>
</div>

## Quick start

**1. Install** (Python 3.10 or newer)

```bash
pip install git+https://github.com/switin2006/CodeCopilot.git
```

**2. Add an API key.** Get a free one from [NVIDIA](https://build.nvidia.com) and put it in a file named `.env` in the `.ouro` folder of your home directory:

```dotenv
NVIDIA_API_KEY="nvapi-..."
```

If the key is missing, Ouro tells you exactly where the file belongs. It also works with [OpenRouter](https://openrouter.ai/keys) and any OpenAI-compatible server: see [Configuration](docs/configuration.md).

**3. Go to your project and start it**

```bash
cd my-project
ouro
```

## What it does

| | |
|---|---|
| 🔍 **Understands your project** | Searches and reads the code before changing anything |
| 🔧 **Makes small, exact edits** | Shows each change as a diff |
| 🧪 **Checks its own work** | Reproduces the bug, then runs your tests |
| ↩️ **Can take it back** | `/undo` restores your files, and never overwrites your own later edits |
| ⚡ **Works in parallel** | Runs several tools at once and can hand side tasks to worker agents |
| 📜 **Hides nothing** | `ouro-logs` shows every message, tool call and output, even live |

## How it works

```mermaid
flowchart LR
    U([Your request]) --> M[Memory]
    M --> L{{Model}}
    L -->|wants a tool| P[Asks you if it changes something]
    P --> T[Tools run in parallel]
    T -->|plain-text result| M
    L -->|finished| A([Answer])
```

Ouro is written from scratch in Python, without an agent framework. The model decides the next step, Ouro carries it out and feeds the result back, until the work is done.

| Problem | What Ouro does about it |
|---|---|
| **Long tasks outgrow the model's memory** | Shortens old steps to a one-line note before dropping any, and always keeps your request |
| **Test runs print thousands of lines** | Shows the model the start and the end, and says how much was cut |
| **Models sometimes return an empty or cut-off reply** | Notices it and asks the model to continue, instead of taking it as the answer |
| **Free APIs get busy** | Waits and tries again, and stops with a clear message if that doesn't help |
| **Agents can run forever** | Stops after 60 steps and reports what's done and what's left |

It has 13 tools: list, find, search, read, write and edit files; run commands and Python; search the web and fetch pages; make a plan; ask you a question; and hand a side task to a worker agent. More in [How it works](docs/how-it-works.md).

## Commands

| | |
|---|---|
| `/undo` | Take back the file changes of the last request |
| `/approvals` | See or reset what you always allow |
| `/persona <name>` | Switch between `coder`, `debugger` and `default` |
| `/tools`, `/help` | List the tools or all commands |
| `/clear` | Start a fresh conversation |
| `ouro-logs latest --follow` | Watch a session live from a second terminal |

## Benchmark

Ouro comes with its own benchmark runner. Each attempt runs in a container without internet access, hidden tests or solutions, and is graded in a fresh one.

| Test | Solved | Average per task |
|---|:---:|---|
| **SWE-bench Verified Mini:** 8 real Django bugs, official grader | **6 of 8** | 19 model calls, 1½ minutes |
| **Aider Polyglot:** 14 hard Python exercises, 3 runs each | **11 of 14** every time | 13 model calls, 2½ minutes |

```mermaid
flowchart LR
    T[Task] --> B
    subgraph B [Sealed container, no internet]
        O[Ouro]
    end
    O <-->|only way out| X[Proxy holds the API key]
    X <--> N[(Model)]
    B -->|patch| G[Fresh container]
    G -->|hidden tests| R([Solved or not])
```

Ouro can't look up a solution, open the test files or see the API key. Only its patch leaves the container, so nothing else it does can influence the grading.

These are small sets, the Django bugs were run once, and in Polyglot a failed first try gets a second one after seeing the failed tests, as in Aider's own benchmark. Both benchmarks are public, so the model may have seen some solutions in training. [Full results and raw data](docs/results/README.md) · [Run it yourself](eval/README.md)

## Safety

- **You approve everything that matters.** File changes, commands and code ask first. Enter means no.
- **"Always allow" stays narrow.** For a command it covers that exact command and nothing else, until you close Ouro.
- **File tools stay in your project** and can't read `.env`, `.git` or other hidden files.
- **Approved commands are not sandboxed.** They can do anything your account can, so read them first.

## Docs

| | |
|---|---|
| [How it works](docs/how-it-works.md) | The agent loop, memory, workers, personas, tools and code structure |
| [Configuration](docs/configuration.md) | Every setting and command, and what to do when something fails |
| [Benchmark results](docs/results/README.md) | Scores, limits and raw data |
| [Running the benchmark](eval/README.md) | Isolation, grading and how to repeat it |

## Development

```bash
git clone https://github.com/switin2006/CodeCopilot.git ouro
cd ouro
python -m venv .venv
.venv\Scripts\activate          # Windows; on macOS / Linux: source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

The tests use a fake model, so they need no API key or network. In a copy like this, the `.env` file goes in the repository folder.

## The name

**Ouro** is short for *ouroboros*, the snake that eats its own tail: find the problem, fix it, test it, go round again. It is also Portuguese for *gold*.

## License

[MIT](LICENSE)
