<div align="center">

<img src="assets/ouro.svg" alt="Ouro icon: a golden snake forming a loop around a terminal prompt" width="150">

# Ouro

**A coding agent that lives in your terminal. It reads your code, fixes the bug and proves it.**

[![Tests](https://img.shields.io/github/actions/workflow/status/switin2006/ouro/tests.yml?branch=main&style=flat-square&label=tests&color=E8891C)](https://github.com/switin2006/ouro/actions/workflows/tests.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-E8891C?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Platforms](https://img.shields.io/badge/runs_on-Windows_%7C_Linux-E8891C?style=flat-square)](.github/workflows/tests.yml)
[![License](https://img.shields.io/badge/license-MIT-E8891C?style=flat-square)](LICENSE)

[Quick start](#quick-start) · [What you can ask](#what-you-can-ask) · [What it does](#what-it-does) · [How it works](#how-it-works) · [Safety](#safety) · [Docs](#docs)

</div>

---

Tell Ouro what you need, in plain words. It finds the right place in your code, makes the change, runs your tests and explains what it did. You decide what it may change, and it works with a free model.

<div align="center">
<img src="assets/demo.gif" alt="A terminal recording: the user reports that December invoices crash. Ouro writes a test that fails, fixes the date calculation after approval, and shows the same test passing under the heading Proven" width="820">

<sub>A real session with a free model. It took 38 seconds; waiting times are shortened.</sub>
</div>

## Quick start

**1. Install** (Python 3.10 or newer)

```bash
pip install git+https://github.com/switin2006/ouro.git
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

## What you can ask

- *"The tests in test_cart.py fail. Find out why and fix it."*
- *"Add a --verbose flag to the command line tool, with a test."*
- *"How does the login work in this project?"*
- *"Rename get_data to load_orders everywhere and make sure nothing breaks."*
- *"Write a script that turns this CSV into a summary by month."*

## What it does

| | |
|---|---|
| 🔍 **Understands your project** | Searches and reads the code before changing anything |
| 🔧 **Makes small, exact edits** | Shows each change as a diff |
| 🧪 **Proves its bug fixes** | The same test has to fail before the fix and pass after it |
| ↩️ **Can take it back** | `/undo` restores your files, and never overwrites your own later edits |
| 💬 **Answers live** | Replies appear as they are written. Ctrl+C stops Ouro at any point and keeps the conversation |
| 📝 **Follows your rules** | Put an `AGENTS.md` file in your project, such as "use tabs" or "run tests with `make test`" |
| 🔁 **Picks up where you left off** | `ouro --continue` goes on with your last conversation in the project |
| ⚡ **Works in parallel** | Runs several tools at once and can hand side tasks to worker agents |
| 📜 **Hides nothing** | `ouro-logs` shows every message, tool call and output, even live |

### Proof, not promises

An AI can say "fixed" when it isn't. So when you report a bug, Ouro first shows you a test that fails because of it, and only then changes the code:

```
╭──────────────────────────── 🧪 Proven ────────────────────────────╮
│  ✗ before the fix  assert 4 == 10                                 │
│  ✓ after the fix   1 passed in 0.12s                              │
│                                                                   │
│  Test     python -m pytest tests/test_cart.py                     │
│  Changed  cart.py                                                 │
│  The test itself stayed the same.                                 │
╰───────────────────────────────────────────────────────────────────╯
```

Ouro runs the test itself both times; the model can't just claim a result. If the test was changed in between, never really ran, or still fails, there is no proof, and Ouro says so. The test stays in your project, so the bug can't come back unnoticed. [What a proof does and doesn't show](docs/how-it-works.md#proving-bug-fixes)

### On GitHub

Label an issue `ouro`, and Ouro opens a pull request with the fix and its proof. The model works in a sealed container without internet or your API key, and a separate step that never runs its code checks the change before it is published. You review and merge. [Set it up for your repository](docs/github-helper.md) or look at the [demo repository](https://github.com/switin2006/ouro-demo).

### In scripts

`-p` does one task and quits. Only the answer goes to standard output, so you can use it in a pipe or a file:

```bash
ouro -p "Summarize what this project does" > summary.md
ouro -p "Fix the failing tests" --yes
```

`--yes` lets Ouro change files and run commands without asking, so use it only on projects you trust.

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

It has 14 tools: list, find, search, read, write and edit files; run commands and Python; prove a bug fix; search the web and fetch pages; make a plan; ask you a question; and hand a side task to a worker agent. More in [How it works](docs/how-it-works.md).

## Commands

| | |
|---|---|
| `ouro --continue` | Go on with your last conversation in this folder |
| `Ctrl+C` | Stop what Ouro is doing and keep the conversation |
| `/undo` | Take back the file changes of the last request |
| `/approvals` | See or reset what you always allow |
| `/persona <name>` | Switch between `coder`, `debugger` and `default` |
| `/tools`, `/help` | List the tools or all commands |
| `/clear` | Start a fresh conversation |
| `ouro-logs latest --follow` | Watch a session live from a second terminal |

## Safety

- **You approve everything that matters.** File changes, commands and code ask first. Enter means no.
- **"Always allow" stays narrow.** For a command it covers that exact command and nothing else, until you close Ouro.
- **File tools stay in your project** and can't read `.env`, `.git` or other hidden files.
- **Approved commands are not sandboxed.** They can do anything your account can, so read them first.

## Does it work?

I tested Ouro on public coding benchmarks with a free model. It fixed **6 of 8 real Django bugs** from SWE-bench and solved **11 of 14 hard Python exercises** from Aider's Polyglot benchmark. These are small sets, so see them as a sign, not a ranking: [how it was measured, limits and raw data](docs/results/README.md).

## Docs

| | |
|---|---|
| [How it works](docs/how-it-works.md) | The agent loop, memory, workers, personas, tools and code structure |
| [Configuration](docs/configuration.md) | Every setting and command, and what to do when something fails |
| [GitHub helper](docs/github-helper.md) | From a labeled issue to a pull request: setup, safety and limits |
| [Benchmark results](docs/results/README.md) | Scores, limits and raw data |
| [Running the benchmark](eval/README.md) | Isolation, grading and how to repeat it |

## Development

```bash
git clone https://github.com/switin2006/ouro.git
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
