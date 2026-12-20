# How Ouro works

## The agent loop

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
- **Live replies:** the CLI streams the model's reply. If the connection drops half-way, Ouro discards the partial text and asks again.
- **Stopping:** Ctrl+C ends the request, including running commands, everything they started, and workers. Unfinished tool calls are marked as stopped, so the conversation stays valid and you can go on.
- **Commands:** they get no keyboard input, so one that asks a question fails instead of waiting forever. When the time limit is reached, the command and everything it started are ended.
- **Project notes:** if the project has an `AGENTS.md`, its first 8,000 characters are added to the prompt of every request, for workers too. Your own request comes first. The notes can't skip approvals.
- **Saved conversations:** after each request the conversation is saved in `sessions/`, next to your `.env` file, one per project. `ouro --continue` loads it; `/clear` deletes it. `/undo` and "always allow" don't carry over. Set `OURO_SESSION_DIR=off` to save nothing.
- **Usage:** after each answer, a line shows model calls, tool calls, tokens, cost (when the provider reports it) and time.
- **Run logs:** every session writes a JSONL file to `runs/`, next to your `.env` file, with each model call and tool call, so you can see exactly what happened. Set `OURO_RUN_LOG_DIR=off` to turn this off. `ouro-logs` lists them; `ouro-logs latest --follow` shows messages, tool calls and outputs live.

## Proving bug fixes

```mermaid
flowchart LR
    W[Write a test] --> B{Ouro runs it}
    B -->|passes| W
    B -->|fails| F[Fix the code]
    F --> A{Ouro runs it again}
    A -->|fails| F
    A -->|passes, test unchanged| P([Proven])
```

- `prove_fix` runs the test before and after the fix and compares the test files. The result comes from these runs, not from the model.
- **What isn't accepted:** a test that passes before the fix, a command that didn't run any test, commands with pipes (they hide whether a test failed), and a test that changed after it failed.
- **When it applies:** with the `debugger` persona, which Ouro picks for bug reports, the first change to existing code is held back once until there is a failing test. Text, HTML and CSS files are never held back. If the bug can't be tested, the model sends the change again and says so. Other personas can use the tool as well.
- **One approval covers both runs**, because the command is the same.
- **What it shows:** this test failed and now passes. It doesn't show that the test covers the whole bug or that nothing else broke, so read the test, and run your full test suite. Files changed by shell commands aren't listed on the card.
- Set `OURO_DISABLED_TOOLS=prove_fix` to turn it off. The published benchmark results were made before it existed, and the benchmark keeps it off.

## Workers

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
- Workers have every tool except `spawn_agent` and `prove_fix`, so they **can't spawn more workers**.
- Up to 4 tool calls, including workers, run **in parallel**. When one of them needs your approval, they run one after another.
- A worker's tool calls go through the **same approval check** as the main agent's.

## Personas

| Persona | Best for | Focus |
|---|---|---|
| **coder** | Building features and refactoring | Matches project conventions, updates and runs tests |
| **debugger** | Fixing bugs and tracing failures | Evidence first: reproduce, fix the root cause, verify |
| **default** | Questions and research | Reads the code or looks things up, then summarizes |

All personas share one working method: explore before changing anything, reproduce bugs, make the smallest change, verify with tests, and finish with a short summary. Each persona adds a short focus section on top.

By default every message is routed to a persona by a small classifier call, with a keyword fallback if that fails. Switching persona keeps the conversation. Use `--persona` to choose one yourself.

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
| 🧪 | `prove_fix` | Run a test before and after a bug fix | ✅ |
| 🌐 | `web_search` | Searches Stack Overflow and Wikipedia, or the whole web with a free Tavily key | |
| 🌍 | `fetch_url` | Fetch a page and extract its text | |
| 🗺️ | `plan` | Create and track a step-by-step plan | |
| ❓ | `question_tool` | Ask you a clarifying question | |
| 🤖 | `spawn_agent` | Hand a sub-task to an isolated worker agent | |

Tools are loaded automatically: drop a function decorated with `@tool` into `ouro/tools/` and it appears on the next start.

## Project structure

```
ouro/                   The agent, installable with pip
├── cli.py              Terminal UI, commands and approval prompt
├── session.py          /undo, "always allow" and saved conversations
├── main.py             The main agent
├── agents/             The agent loop (core.py), workers and persona router
├── tool_registry.py    Loads tools, checks approval, turns results into plain text
├── tools/              The 14 tools, one file each
├── utils/              Settings, memory, prompts, run logs, path sandbox, stopping, proofs
├── variants/           Prompt versions as JSON; v000 is the original
└── viewlog.py          ouro-logs: shows run logs
helper/                 GitHub helper: fix.py works on an issue, publish.py opens the pull request
eval/                   Benchmark: tasks, isolated runner and grading
tests/                  Test suite, run on GitHub for Windows and Linux
docs/                   These pages and the raw benchmark results
```
