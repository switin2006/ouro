# Ouro

**A coding agent that proves its bug fixes. Use it in your terminal, or label a GitHub issue and get a pull request.**

![A real session: Ouro writes a failing test, fixes the bug and shows the same test passing](https://raw.githubusercontent.com/switin2006/ouro/main/assets/demo.gif)

AI tools often say "fixed" when nothing is fixed. Ouro shows you: a test that fails because of the bug, then the fix, then the same test passing. It's free and open source, and it works with a free model.

## Start

**1. Install it** (Python 3.10 or newer). [pipx](https://pipx.pypa.io) keeps it apart from your projects:

```bash
pipx install ouro-cli
```

`pip install ouro-cli` works too. The package is called `ouro-cli`, the command is `ouro`. The packages `ouro`, `ouro-agent` and `ourocode` are other projects; don't install them in the same environment.

**2. Save your key.** [NVIDIA](https://build.nvidia.com) has free ones; [OpenRouter](https://openrouter.ai/keys) works too.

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

Something doesn't work? `ouro --doctor` checks your key, the model and the settings, and says how to fix them.

## What it can do

- **Prove its work:** for a bug fix or a new feature, the same test has to fail before the change and pass after it.
- **Plan first:** `/plan <task>` only reads your code and shows you a plan to accept, edit or refuse.
- **Remember:** it summarizes long conversations and keeps notes between sessions. `/init` writes an `AGENTS.md` for your project.
- **Check the result:** it finds syntax errors right after each edit, and `/review` has a second agent look for mistakes.
- **Follow your rules:** decide what it may do without asking, and what never ([permissions](https://github.com/switin2006/ouro/blob/main/docs/permissions.md)).
- **Use the right method:** it comes with skills for writing strong tests, finding hard bugs and contributing to other projects.
- **Grow with you:** add your own commands, skills, subagents and hooks ([extending](https://github.com/switin2006/ouro/blob/main/docs/extending.md)), or connect other tools through MCP ([connecting tools](https://github.com/switin2006/ouro/blob/main/docs/mcp.md)).

## Good to know

- Ouro asks before it changes a file or runs a command. `/undo` takes file changes back.
- `ouro -p "task"` does one task and quits, with `--output-format json` for scripts. `ouro --continue` goes on with your last conversation.
- The files it reads are sent to the model provider you chose.

[Full README](https://github.com/switin2006/ouro) · [Use it on GitHub issues](https://github.com/switin2006/ouro/blob/main/docs/github-helper.md) · [How it works](https://github.com/switin2006/ouro/blob/main/docs/how-it-works.md) · [Configuration](https://github.com/switin2006/ouro/blob/main/docs/configuration.md)
