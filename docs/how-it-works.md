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
- **Step limit:** the main agent gets 60 model calls per request and subagents 30 (both configurable). At the limit, Ouro asks the model for a summary of what it did and what is left, instead of stopping silently.
- **Readable tool output:** tools return JSON for the terminal display, but the model gets plain text. Output longer than 12,000 characters keeps its start and end, with a note on what was cut.
- **Memory:** your latest request is always kept, and a tool call is never separated from its result. When the window is 80% full, the older part of the conversation is summarized. If that isn't enough or fails, older steps are shortened (their output becomes a one-line note), and only then dropped. Details: [Memory](memory.md).
- **Project map:** every request comes with a short outline of the most used files and what they define.
- **Live replies:** the CLI streams the model's reply. If the connection drops half-way, Ouro discards the partial text and asks again.
- **Stopping:** Ctrl+C ends the request, including running commands, everything they started, and subagents. Unfinished tool calls are marked as stopped, so the conversation stays valid and you can go on.
- **Commands:** they get no keyboard input, so one that asks a question fails instead of waiting forever. When the time limit is reached, the command and everything it started are ended.
- **Project notes:** if the project has an `AGENTS.md`, its first 8,000 characters are added to the prompt of every request, for subagents too. Your own request comes first. The notes can't skip approvals.
- **Saved conversations:** after each request the conversation is saved in `sessions/`, next to your `.env` file, with the newest 30 of each project. `ouro --continue` loads the last one, `/resume` lets you choose, and `/clear` deletes the current one. `/undo` and "always allow" don't carry over. Set `OURO_SESSION_DIR=off` to save nothing.
- **Usage:** after each answer, a line shows model calls, tool calls, tokens, cost (when the provider reports it) and time.
- **Run logs:** every session writes a JSONL file to `runs/`, next to your `.env` file, with each model call and tool call, so you can see exactly what happened. Set `OURO_RUN_LOG_DIR=off` to turn this off. `ouro-logs` lists them; `ouro-logs latest --follow` shows messages, tool calls and outputs live.

## Proving changes

```mermaid
flowchart LR
    W[Write a test] --> B{Ouro runs it}
    B -->|passes| W
    B -->|fails| F[Change the code]
    F --> A{Ouro runs it again}
    A -->|fails| F
    A -->|passes| S[Try small mistakes in a copy]
    S -->|test misses a real one| T[Make the test stronger]
    T --> A
    S --> P([Proven])
```

Bug fixes and new features are proven the same way: a test fails before the change and passes after it. Ouro runs it itself, checks how strong it is, and `/proof` saves a report. When it applies, what counts, and the limits: [Proofs](proofs.md).

## Reading before editing

Ouro remembers which files the model has read in the conversation, and when. An edit to a file it never read, or that changed since, through a command, you or `/undo`, is refused before you're asked to approve it, and the model is told to read the file again. This stops edits based on a guess or an outdated copy. New files can always be created.

## Checking after editing

After each file change, Ouro checks the file for syntax errors and, in Python, for names that don't exist, and adds new problems to the result the model gets. Projects can add their own commands, such as a linter. If a changed file is still broken when the model wants to answer, it is reminded once. Details: [Automatic checks](checks.md).

## Permission modes and plan mode

Every tool call passes one check before anything runs: deny rules, then the mode, then ask and allow rules from the settings files, then you. The main agent and subagents share it. In plan mode the model is only offered the reading tools and `exit_plan_mode`, and a change it calls anyway is refused. When you accept the plan, the mode changes and the same request goes on with the editing tools. Details: [Permissions](permissions.md).

## Tools of other programs

`utils/mcp.py` is an MCP client written from scratch on Python's standard library. It speaks both generations of the protocol: the one since 2026-07-28, where every request stands alone, and the older ones that start with a handshake. It asks a server in the new way first and falls back to the old one. Servers connect in the background, so a slow one doesn't hold up the start.

A big server can have so many tools that their descriptions alone fill a small model's memory. Above about 6,000 tokens, the model only gets the names and `find_tools`, and the full description of a tool once it was found. Details: [Connecting tools](mcp.md).

## To-do list

For work with several steps, the model keeps a checklist with `todo_write`. You see it in the terminal:

```
    ☑ Find where invoices are dated
    ◉ Fix the December rollover
    ☐ Add a test for December
```

The model sends the whole list each time and keeps one item in progress. If it tries to finish while items it set in this request are still open, it's reminded once.

## Subagents

```mermaid
flowchart LR
    O[Main agent] -->|task + context| S[spawn_agent]
    S --> E[explore: search and read]
    S --> G[general: can also edit and run]
    E -->|answer| O
    G -->|answer| O
```

- There is **one main agent** with one prompt. It hands self-contained parts of the work to subagents, which run the **same loop** with fresh memory and only the `context` the main agent passes them. Only their final answer comes back, so their searching doesn't fill the main agent's memory.
- **explore** subagents can only list, find, search, read and look things up on the web. Several can run at once.
- **general** subagents can also edit files and run commands, with your approval as usual. They can't start further subagents, prove fixes, write the to-do list or save notes.
- You can **define your own** in `.ouro/agents`: one of these two types with your instructions. [Extending](extending.md#subagents)
- Up to 4 tool calls, subagents included, run **in parallel**. When one of them needs your approval, they run one after another.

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
| 🧪 | `prove_fix` | Run a test before and after a fix or a new feature, and check its strength | ✅ |
| 🌐 | `web_search` | Searches Stack Overflow and Wikipedia, or the whole web with a free Tavily key | |
| 🌍 | `fetch_url` | Fetch a page and extract its text | |
| 📝 | `todo_write` | Keep a checklist for work with several steps | |
| 🗺️ | `repo_map` | Show what the files in a folder define | |
| 🧠 | `remember` | Save a note for later conversations | ✅ |
| 📋 | `exit_plan_mode` | Show you a plan; only in plan mode | |
| ❓ | `question_tool` | Ask you a clarifying question | |
| 📘 | `use_skill` | Read a skill, only offered if there are any | |
| 🔎 | `find_tools` | Find a tool of a connected MCP server, only offered if there are too many to show | |
| 🤖 | `spawn_agent` | Hand a self-contained task to an explore or general subagent | |

Tools are loaded automatically: drop a function decorated with `@tool` into `ouro/tools/` and it appears on the next start.

## Project structure

```
ouro/                   The agent, installable with pip
├── cli.py              Terminal UI, commands and approval prompt
├── session.py          /undo, /rewind, "always allow" and saved conversations
├── commands.py         /init, /model, /resume, /doctor and other commands
├── permissions.py      Permission modes and rules from settings files
├── review.py           /review: collects the changes for a second agent
├── main.py             The main agent
├── agents/             The agent loop (core.py) and subagents (worker.py)
├── tool_registry.py    Loads tools, checks approval, turns results into plain text
├── tools/              The 19 tools, one file each
├── utils/              Settings, memory, notes, project map, automatic checks, hooks, plans, MCP client, your own commands and skills, test strength, prompts, run logs, path sandbox, stopping, proofs
├── skills/             The skills that come with Ouro, as Markdown
├── variants/           Prompts as JSON: one for the main agent, one per subagent type
└── viewlog.py          ouro-logs: shows run logs
helper/                 GitHub helper: fix.py works on an issue, publish.py opens the pull request
eval/                   Benchmark: tasks, isolated runner and grading
tests/                  Test suite, run on GitHub for Windows and Linux
docs/                   These pages and the raw benchmark results
```
