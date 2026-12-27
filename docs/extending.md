# Your own commands, skills, subagents and hooks

You can teach Ouro how you work without changing its code. Everything lives in the `.ouro/` folder of your project, which you can commit for your team. To have something in every project, put it in `~/.ouro/` instead.

| | What it is | File |
|---|---|---|
| **Command** | A request you type often, under a short name | `.ouro/commands/fix-issue.md` |
| **Skill** | Instructions Ouro reads by itself when a task needs them | `.ouro/skills/release/SKILL.md` |
| **Subagent** | A helper with its own job | `.ouro/agents/reviewer.md` |
| **Hook** | A program of yours that runs at a certain moment | `"hooks"` in `.ouro/settings.json` |

`/commands`, `/skills`, `/agents` and `/hooks` show what there is, and what is wrong with a file that can't be used. Names use letters, digits, `-` and `_`. If you and the project have a file with the same name, yours wins.

## Commands

`.ouro/commands/fix-issue.md`:

```markdown
---
description: Fix an issue from our list
---
Read docs/issues/$1.md and fix that issue. Then add a line to CHANGELOG.md.
```

Now `/fix-issue 12` sends this text, with `12` in place of `$1`.

- `$1` to `$9` are the words you typed after the command, `$ARGUMENTS` is all of them. Without any of these, they are added at the end.
- `@file` works in a command, as in any message.
- The description is optional. Commands work in scripts too: `ouro -p "/fix-issue 12"`.
- Ouro's own commands can't be replaced.

## Skills

A skill is for knowledge that only some tasks need, so it doesn't fill the model's memory in all others.

`.ouro/skills/release/SKILL.md`:

```markdown
---
description: How we publish a release. Use it when asked to release or to raise the version.
when: publish release, new release, raise version
---
1. Raise the version in pyproject.toml.
2. Move the "Unreleased" part of CHANGELOG.md under the new version.
3. Follow checklist.md in this folder.
```

There are three ways a skill gets used:

1. **By its phrases.** If your message contains one of the phrases after `when`, Ouro adds the skill to it and tells you. This is the reliable way. A phrase fits if its words appear in that order with at most three others between them, so `raise version` fits "raise the version". `*` stands for the rest of a word: `test*` fits "tests" and "testing".
2. **By you:** `/release`.
3. **By the model.** It always sees the names and descriptions and can read a skill when a task fits. Small models rarely do, so don't count on it.

Other files in the folder, such as `checklist.md`, are read when the skill mentions them.

### Skills that come with Ouro

| Skill | What it is for |
|---|---|
| `write-tests` | Tests that notice mistakes: limits, errors, exact values |
| `debug` | Finding the cause of a hard bug instead of guessing. Only added for signs of one, such as "only sometimes" or "still broken"; `/debug` starts it any time |
| `contribute` | Preparing a change for someone else's project by its own rules |

In a small comparison with the free default model, `write-tests` and `contribute` gave clearly better results; `debug` made no difference on bugs that Ouro solves anyway. Skills make requests longer: expect up to about three times the tokens.

A skill of yours with the same name replaces one of these. `OURO_SKILLS=off` in `.env` hides them.

For rules that count for *every* task, use `AGENTS.md`; `/init` writes one for you.

## Subagents

`.ouro/agents/reviewer.md`:

```markdown
---
description: Checks database code for slow queries
type: explore
---
Look only at database queries. Report each slow one with its file and line, and how to make it faster.
```

Ouro can now hand work to it, or you ask: "have the reviewer look at orders.py".

- `type: explore` (the default) can only search and read. `type: general` can also change files and run commands, and asks you as usual.

## Hooks

```json
{
  "hooks": {
    "before_tool":    [{"match": "Bash(git commit*)", "run": "python scripts/check.py"}],
    "after_tool":     [{"match": "Edit(src/**)", "run": "npm run lint"}],
    "before_request": [{"run": "git status --short"}],
    "after_answer":   [{"run": "pytest -q"}]
  }
}
```

| Hook | When it runs | If the command succeeds | If it fails (exit code other than 0) |
|---|---|---|---|
| `before_tool` | Before a tool, and before you are asked | Goes on | The tool doesn't run, and Ouro is told why |
| `after_tool` | After a tool | Goes on | Ouro sees the output and can fix it |
| `before_request` | Before your message is sent | Its output is added to your message | The message isn't sent |
| `after_answer` | When Ouro thinks it is done | Goes on | Ouro gets the output and works on, once per request |

- `match` is a rule as in [Permissions](permissions.md#rules). Without it, the hook runs for every tool.
- The command runs in the project folder and gets the details as JSON on its standard input: `event`, `project`, and depending on the hook `tool`, `args`, `result`, `request` or `answer`.
- It is stopped after 60 seconds, which counts as a failure.
- Tools that subagents use trigger the tool hooks too.
- To run a linter on each changed file, [checks](checks.md#your-own-checks) are simpler.

## Safety

- **Hooks run programs without asking you.** So the hooks of a project only count after you agreed to them once, and again after each change; see [Trusting a project's settings](permissions.md#trusting-a-projects-settings).
- **Deny rules cover hooks too:** a hook whose command you denied doesn't run.
- **Commands, skills and subagents are only text.** They can't run anything by themselves or change a permission. Still, look at them in a project you downloaded, as you would with its `AGENTS.md`: `/commands`, `/skills` and `/agents` list them.
- Ouro's file tools can't change anything in `.ouro/`.
