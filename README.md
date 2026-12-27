<div align="center">

<img src="assets/ouro.svg" alt="Ouro icon: a golden snake forming a loop around a terminal prompt" width="150">

# Ouro

**A coding agent that proves its bug fixes. Use it in your terminal, or label a GitHub issue and get a pull request.**

[![Tests](https://img.shields.io/github/actions/workflow/status/switin2006/ouro/tests.yml?branch=main&style=flat-square&label=tests&color=E8891C)](https://github.com/switin2006/ouro/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/ouro-cli?style=flat-square&color=E8891C)](https://pypi.org/project/ouro-cli/)
[![Python](https://img.shields.io/badge/python-3.10%2B-E8891C?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![Platforms](https://img.shields.io/badge/runs_on-Windows_%7C_Linux-E8891C?style=flat-square)](.github/workflows/tests.yml)
[![License](https://img.shields.io/badge/license-MIT-E8891C?style=flat-square)](LICENSE)

[In your terminal](#use-it-in-your-terminal) · [On GitHub](#use-it-on-github) · [What it does](#what-it-does) · [How it works](#how-it-works) · [Safety](#safety) · [Docs](#docs)

</div>

---

AI tools often say "fixed" when nothing is fixed. Ouro shows you: a test that fails because of the bug, then the fix, then the same test passing. It's free and open source, and it works with a free model.

<div align="center">
<img src="assets/demo.gif" alt="A terminal recording: the user reports that December invoices crash. Ouro writes a test that fails, fixes the date calculation after approval, and shows the same test passing under the heading Proven" width="820">

<sub>A real session with a free model. It took 38 seconds; waiting times are shortened.</sub>
</div>

## Two ways to use it

| | In your terminal | On GitHub |
|---|---|---|
| **You** | Describe the problem in plain words | Add the label `ouro` to an issue |
| **Ouro** | Asks before each change and shows you the proof | Opens a pull request with the fix and the proof |
| **Good for** | Working on your own code | Clearing small bugs out of your issue list |
| **Languages** | Any, with the tools installed on your computer | Python by default, others with a [container image](docs/github-helper.md#set-it-up) |

Both need an API key. [NVIDIA](https://build.nvidia.com) has free ones; [OpenRouter](https://openrouter.ai/keys) works too.

## Use it in your terminal

**1. Install it.** You need Python 3.10 or newer. The first time can take a minute or two.

```bash
pip install ouro-cli
```

If your system doesn't allow that, use `pipx install ouro-cli`. The package is called `ouro-cli`, the command is `ouro`.

**2. Save your key**, with your own key in place of `nvapi-...`.

Windows (PowerShell):

```powershell
mkdir ~/.ouro -Force; Add-Content ~/.ouro/.env 'NVIDIA_API_KEY=nvapi-...'
```

Linux and macOS:

```bash
mkdir -p ~/.ouro && echo 'NVIDIA_API_KEY=nvapi-...' >> ~/.ouro/.env
```

**3. Start it in your project** and tell it what's wrong.

```bash
cd my-project
ouro
```

Ouro asks before it changes a file or runs a command: `y` allows it, Enter refuses, and `/undo` takes file changes back. Other models and settings are in [Configuration](docs/configuration.md).

### What you can ask

- *"Bug: invoices sent in December crash."*
- *"The tests in test_cart.py fail. Find out why and fix it."*
- *"Add a --verbose flag to the command line tool, with a test."*
- *"How does the login work in this project?"*
- *"Rename get_data to load_orders everywhere and make sure nothing breaks."*
- *"Write a script that turns this CSV into a summary by month."*

### In scripts

`-p` does one task and quits. Only the answer goes to standard output, so you can use it in a pipe or a file:

```bash
ouro -p "Summarize what this project does" > summary.md
ouro -p "Fix the failing tests" --yes
ouro -p "Fix the failing tests" --yes --output-format json
```

The last one prints a JSON object with the answer, the changed files, the proof and the usage. [Output for programs](docs/configuration.md#output-for-programs)

`--yes` lets Ouro change files and run commands without asking, so use it only on projects you trust.

## Use it on GitHub

**1.** In your repository, add your key under *Settings → Secrets and variables → Actions* as `NVIDIA_API_KEY`.

**2.** Under *Settings → Actions → General*, tick *Allow GitHub Actions to create and approve pull requests*.

**3.** Create a label named `ouro`.

**4.** Add this file as `.github/workflows/ouro.yml`, with the commands that install your project and its test tools:

```yaml
name: ouro
on:
  issues:
    types: [labeled]
permissions:
  contents: write
  issues: write
  pull-requests: write
jobs:
  ouro:
    uses: switin2006/ouro/.github/workflows/fix-issue.yml@main
    with:
      setup: pip install -r requirements.txt pytest
    secrets:
      NVIDIA_API_KEY: ${{ secrets.NVIDIA_API_KEY }}
```

Now add the label to an issue. After a few minutes there is a pull request, or a comment that says why not. **See a real one:** [issue](https://github.com/switin2006/ouro-demo/issues/2) → [pull request](https://github.com/switin2006/ouro-demo/pull/5).

**Is that safe?** Anyone can write an issue, so the part that runs the model can't change your repository, and has no internet and no access to your key. A separate part checks the change and opens the pull request, and never runs the model's code. Only people with write access can start it, and nothing is merged without you. The issue and the code Ouro reads are sent to the model provider, so don't use it on code that has to stay private. [All details](docs/github-helper.md)

## What it does

| | |
|---|---|
| 🔍 **Understands your project** | Searches and reads the code before changing anything |
| 🔧 **Makes small, exact edits** | Shows each change as a diff, and never edits a file it hasn't read |
| 🧪 **Proves its work** | For bug fixes and new features, the same test has to fail before the change and pass after it |
| ↩️ **Can take it back** | `/undo` restores your files, and never overwrites your own later edits |
| 💬 **Answers live** | Replies appear as they are written. Ctrl+C stops Ouro at any point and keeps the conversation |
| 📝 **Follows your rules** | Put an `AGENTS.md` file in your project, such as "use tabs" or "run tests with `make test`". `/init` writes one for you |
| 📘 **Knows some crafts** | Comes with skills for writing strong tests, finding hard bugs and contributing to other projects. [Skills](docs/extending.md#skills-that-come-with-ouro) |
| 🧩 **Learns your ways** | Add your own commands, skills, subagents and hooks as small files. [Extending](docs/extending.md) |
| 🔌 **Connects to other tools** | Databases, GitHub, documentation and more, through MCP servers. [Connecting tools](docs/mcp.md) |
| 🔁 **Picks up where you left off** | `ouro --continue` goes on with your last conversation in the project, `/resume` with an earlier one |
| 💪 **Tests its tests** | Makes small mistakes on purpose, in a copy, to see if the test behind a proof would notice. [Proofs](docs/proofs.md) |
| 🕵️ **Second opinion** | `/review` has another agent look for mistakes in your changes |
| 🔍 **Checks its own edits** | Finds syntax errors and undefined names right after each change, and runs your linter if you want. [Automatic checks](docs/checks.md) |
| 🧠 **Remembers** | Summarizes long conversations instead of forgetting them, and keeps notes between sessions. [Memory](docs/memory.md) |
| 🗺️ **Knows its way around** | Starts with a map of your project's most used files and what they define |
| ✅ **Shows its plan** | Keeps a to-do list for bigger tasks, which you see as a checklist |
| ⚡ **Works in parallel** | Runs several tools at once, and hands searches and side tasks to subagents |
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

It has 19 tools: list, find, search, read, write and edit files; run commands and Python; prove a bug fix; search the web and fetch pages; keep a to-do list; map the project; save notes; show you a plan; ask you a question; read a skill; find a tool of a connected server; and hand a task to a subagent. More in [How it works](docs/how-it-works.md).

## Commands

| | |
|---|---|
| `ouro --continue` | Go on with your last conversation in this folder |
| `Ctrl+C` | Stop what Ouro is doing and keep the conversation |
| `@file` | Send a file with your message: `@app.py`, `@app.py:10-40` or `@folder/` |
| `/undo` | Take back the file changes of the last request |
| `/rewind` | Go back to before an earlier message: code, conversation or both |
| `Shift+Tab` | Switch mode: `default` asks, `accept-edits` lets file changes through, `plan` only reads and proposes a plan |
| `/approvals` | See or reset what you always allow |
| `/remember`, `/memory` | Save a note for later conversations, or show the saved ones |
| `/plan <task>` | Plan a task first; plans are saved, so you can edit one or carry it out later |
| `/init` | Explore the project and write its `AGENTS.md` |
| `/resume` | Go back to an earlier conversation in this folder |
| `/model` | Show, find or switch the model |
| `/review`, `/security-review` | A second agent looks for mistakes, or for security problems, in the changes |
| `/proof` | Save a report of the last proof, for a pull request |
| `/compact` | Summarize a long conversation to make room |
| `/context`, `/cost` | What fills the model's memory, and the totals of the session |
| `/mcp` | Show the connected MCP servers and their tools |
| `/doctor` | Check the key, the model and the settings, and say how to fix what's wrong |
| `/export` | Save the conversation as a file |
| `/tools`, `/help` | List the tools or all commands |
| `/clear` | Start a fresh conversation |
| `ouro-logs latest --follow` | Watch a session live from a second terminal |

## Safety

- **You approve everything that matters.** File changes, commands and code ask first. Enter means no.
- **"Always allow" stays narrow.** For a command it covers that exact command and nothing else, until you close Ouro.
- **Your own rules** in `.ouro/settings.json`, such as `"allow": ["Bash(pytest*)"]` or `"deny": ["Edit(migrations/**)"]`. Deny always wins, and an allowed command can't carry a second one. [Permissions](docs/permissions.md)
- **Downloaded projects can't loosen your settings.** If a project brings its own rules or commands, Ouro shows them and asks first.
- **Plan first** with Shift+Tab: Ouro only reads, then shows a plan for you to accept or change.
- **File tools stay in your project** and can't read `.env`, `.git` or other hidden files.
- **Approved commands are not sandboxed** in the terminal. They can do anything your account can, so read them first.
- **Tools of MCP servers ask first**, each one by itself, and a project's servers only start after you agree.
- **Your code goes to the model provider.** Ouro sends the files it reads to the provider you chose, so check that you're allowed to share them.

## Does it work?

I tested Ouro on public coding benchmarks with a free model. It fixed **6 of 8 real Django bugs** from SWE-bench and solved **11 of 14 hard Python exercises** from Aider's Polyglot benchmark. These are small sets, so see them as a sign, not a ranking: [how it was measured, limits and raw data](docs/results/README.md).

## Docs

| | |
|---|---|
| [How it works](docs/how-it-works.md) | The agent loop, memory, proofs, subagents, tools and code structure |
| [Memory](docs/memory.md) | Long conversations, notes, `@file` and the project map |
| [Proofs and reviews](docs/proofs.md) | What counts as a proof, test strength, reports and `/review` |
| [Extending](docs/extending.md) | Your own commands, skills, subagents and hooks |
| [Connecting tools](docs/mcp.md) | MCP servers: setup, permissions and safety |
| [Automatic checks](docs/checks.md) | What is checked after each edit, and adding your own commands |
| [Permissions](docs/permissions.md) | Modes, allow and deny rules, plan mode and rewind |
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

Found a bug or have an idea? [Open an issue](https://github.com/switin2006/ouro/issues).

## The name

**Ouro** is short for *ouroboros*, the snake that eats its own tail: find the problem, fix it, test it, go round again. It is also Portuguese for *gold*.

## License

[MIT](LICENSE)
