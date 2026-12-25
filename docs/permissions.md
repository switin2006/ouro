# Permissions

Ouro reads and searches freely. Before it changes a file or runs a command, it asks, unless a **mode** or a **rule** says otherwise.

## Modes

| Mode | Reading | File changes | Commands |
|---|---|---|---|
| `default` | free | ask | ask |
| `accept-edits` | free | free | ask |
| `plan` | free | refused | refused |
| `bypass` | free | free | free |

- **Shift+Tab** switches between `default`, `accept-edits` and `plan`. The mode is shown in the prompt and in the line below it.
- `/mode <name>` switches to any mode, `bypass` included. `ouro --mode plan` starts in one.
- `ouro -p "task" --yes` runs in `bypass`.
- `/undo` and `/rewind` work in every mode.

Use `bypass` only on projects you trust, or in a throwaway copy. Deny rules still apply in it.

## Plan mode

In plan mode, Ouro only reads and searches, then shows you a plan:

```
╭─────────────── 📋 Ouro's plan ───────────────╮
│ 1. Add to_kelvin(c) to temps.py              │
│ 2. Add test_to_kelvin to tests/test_temps.py │
│ 3. Run pytest                                │
╰──────────────────────────────────────────────╯
  a = yes, and let file changes through   y = yes, ask about each change   e = edit it first   N = no, keep planning
```

- **a** carries it out in `accept-edits` mode, **y** in `default` mode. Either way, Ouro starts right away.
- **e** opens the plan in your editor (`VISUAL` or `EDITOR`, else Notepad or nano), then shows it again.
- **N** asks what should change, and Ouro revises the plan.
- With `ouro -p` nobody can answer, so the plan is the answer and nothing changes.

Plans are saved as Markdown files next to your `.env` file, in `plans/`. While Ouro carries one out, the plan stays in its instructions, even if a long conversation is summarized.

```
/plan add a dark mode      switch to plan mode and plan this
/plan                      show the latest plan
/plan list                 show the saved plans
/plan edit 2               change plan 2 in your editor
/plan run 2                carry out plan 2
```

## Rules

Rules go in a settings file, under `permissions`:

```json
{
  "permissions": {
    "mode": "default",
    "allow": ["Bash(pytest*)", "Bash(git status)", "Edit(docs/**)"],
    "ask":   ["Edit(setup.py)"],
    "deny":  ["Bash(git push*)", "Edit(migrations/**)", "Read(secrets/**)"]
  }
}
```

| Rule | Covers |
|---|---|
| `Bash(pattern)` | Commands that match the pattern, and the test command of a proof |
| `Edit(path)` | File changes: `edit_file` and `write_file` |
| `Read(path)` | Reading and searching: `read_file`, `grep_tool`, `glob_tool`, `list_files`, `repo_map`, and files attached with `@` |
| `Python` | Running Python snippets (`code_exec`) |
| `WebFetch(site)` | Fetching pages from that site and its subdomains |
| `WebSearch` | Searching the web |
| `Mcp(server)` | Every tool of that [MCP server](mcp.md); `Mcp(github__get_*)` covers some of them |
| `Remember` | Saving [notes](memory.md#notes) for later conversations |

- `*` matches anything, including `/`. Paths are relative to the project.
- The name alone, such as `Bash`, covers every use.
- **Deny always wins**, then ask, then allow. A denied call never asks you; Ouro is told which rule refused it.
- **An allow rule never covers a chain.** `Bash(pytest*)` allows `pytest -q`, but not `pytest; rm -rf build` or `pytest | sh`. That only goes through if the rule is the exact command.
- **A deny rule sees inside a chain.** `Bash(git push*)` also refuses `pytest && git push`.

## Settings files

| File | For |
|---|---|
| `~/.ouro/settings.json` | You, in every project |
| `.ouro/settings.json` | The project; you can commit it for your team |
| `.ouro/settings.local.json` | You, in this project only; add it to `.gitignore` |

Later files add their rules to earlier ones, and the last one that names a mode wins. Changes count right away, without a restart. `/permissions` shows the mode, every rule and where it comes from, and any mistakes in the files.

## Trusting a project's settings

A project you downloaded can bring its own `.ouro` folder. So Ouro shows you what its two settings files would loosen, and asks before it uses that:

- `allow` rules
- the modes `accept-edits` and `bypass`
- [check commands](checks.md#your-own-checks)
- [hooks](extending.md#hooks)
- [MCP servers](mcp.md), also those in `.mcp.json`

If you say no, only those parts are ignored; `ask` and `deny` rules count either way. You're asked again when the file changes. With `ouro -p` in a script, nobody can answer, so they are ignored until you agreed once in a terminal. Your own `~/.ouro/settings.json` needs no trust.

**Ouro can't change these files.** Its file tools never reach hidden folders such as `.ouro`, so the model can't give itself more permissions. A command could still write there, but then you're asked about the change before it counts.

## Rewind

`/rewind` lists your recent messages. Pick one, then choose what goes back to how it was before that message:

1. **code and conversation**
2. **conversation only**
3. **code only**

When the conversation goes back, your message is put back in the input line, so you can change it and send it again. File changes made through Ouro's file tools are taken back; a file you changed yourself since is left alone. What commands changed can't be taken back.
