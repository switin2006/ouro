# Configuration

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
| `TAVILY_API_KEY` | — | Optional: search the whole web instead of Stack Overflow and Wikipedia |
| `OURO_CONTEXT_LIMIT` | `64000` | The model's context window, in tokens |
| `OURO_MAX_OUTPUT_TOKENS` | `8192` | Longest reply per model call |
| `OURO_TEMPERATURE` | `0.1` | Sampling temperature |
| `OURO_MAX_TURNS` | `60` | Model calls per request (main agent) |
| `OURO_WORKER_MAX_TURNS` | `30` | Model calls per task (subagents) |
| `OURO_MAX_TOOL_OUTPUT` | `12000` | Longest tool output the model sees, in characters |
| `OURO_BASH_TIMEOUT_MS` | `120000` | Default timeout for shell commands |
| `OURO_DISABLED_TOOLS` | — | Comma-separated tools to hide, e.g. `web_search,fetch_url` |
| `OURO_REPO_MAP` | on | `off` leaves the [project map](memory.md#project-map) out of the prompt |
| `OURO_CHECKS` | on | `off` turns [automatic checks](checks.md) off |
| `OURO_STRENGTH` | on | `off` skips the [strength check](proofs.md#how-strong-is-the-test) of proofs |
| `OURO_SKILLS` | on | `off` hides the [skills that come with Ouro](extending.md#skills-that-come-with-ouro); yours stay |
| `OURO_VARIANT` | `v001` | Prompt version to use, a folder in `ouro/variants/` |
| `OURO_RUN_LOG_DIR` | `runs/` next to the `.env` file | Where run logs go; `off` turns them off |
| `OURO_SESSION_DIR` | `sessions/` next to the `.env` file | Where conversations are saved for `--continue`; `off` saves nothing |

Parallel tool calls (4) are set in code.

## Starting Ouro

| Command | What it does |
|---|---|
| `ouro` | Work on the current folder |
| `ouro --workdir path/to/project` | Work on another folder |
| `ouro --continue` (`-c`) | Go on with the last conversation in this folder |
| `ouro -p "task"` | Do one task, print the answer and quit. Asks for approval if it runs in a terminal, otherwise refuses changes |
| `ouro -p "task" --yes` | The same, but allows every file change and command (`bypass` mode). Only for projects you trust |
| `ouro -p "task" --output-format json` | Print one JSON object with all results; `stream-json` prints each step too. See [below](#output-for-programs) |
| `ouro --review` | Have a second agent look for mistakes in the changes since the last commit; `--review "the login"` sets a focus |
| `ouro --doctor` | Check the key, the model and the settings, and say how to fix what's wrong |
| `ouro --mode plan` | Start in a permission mode: `default`, `accept-edits`, `plan` or `bypass`; see [Permissions](permissions.md) |
| `ouro-logs` | List recent sessions; `ouro-logs latest --follow` watches the current one |

## Permissions

Modes, allow and deny rules, plan mode and `/rewind` have their own page: [Permissions](permissions.md).

## Commands

| Command | Action |
|---|---|
| `/help` | Show all commands |
| `/tools` | List loaded tools |
| `/undo` | Take back the file changes of the last request |
| `/rewind` | Go back to before an earlier message: code, conversation or both |
| `/mode [name]` | Show or switch the permission mode |
| `Shift+Tab` | Switch between `default`, `accept-edits` and `plan` |
| `/permissions` | Show the mode, your rules and the settings files |
| `/approvals` | Show what you always allow; `/approvals clear` resets it |
| `/review [focus]` | A second agent looks for mistakes in the changes; see [Proofs and reviews](proofs.md) |
| `/security-review [focus]` | The same, but only for security problems |
| `/plan <task>` | Plan a task first; `/plan`, `/plan list`, `/plan edit` and `/plan run` work with [saved plans](permissions.md#plan-mode) |
| `/init [extra wishes]` | Explore the project and write or improve its `AGENTS.md` |
| `/model [name]` | Show the model, list those with a name like it, or switch until you close Ouro |
| `/resume` | Go back to one of the earlier conversations in this folder; the newest 30 are kept |
| `/context` | Show what fills the model's memory |
| `/cost` | Show the totals of this session |
| `/doctor` | Check the key, the model and the settings |
| `/export [file.md]` | Save the conversation as a Markdown file |
| `/mcp [name]` | Show the connected [MCP servers](mcp.md), or the tools of one; `/mcp restart <name>` connects again |
| `/commands`, `/skills`, `/agents`, `/hooks` | Show what you added; see [Extending](extending.md) |
| `/proof [file.md]` | Save a report of the last proof |
| `/compact` | Summarize the conversation so far to make room |
| `/remember [personal] <fact>` | Save a note about this project, or for every project |
| `/memory` | Show the saved notes; `/memory forget 2` removes one |
| `@file` | Send a file with your message: `@app.py`, `@app.py:10-40`, `@folder/`; see [Memory](memory.md) |
| `/clear` | Clear the conversation, including the saved copy |
| `/cwd` | Show the working folder |
| `Ctrl+C` | Stop the current request and keep the conversation |
| `exit` / `quit` | Quit |

Exit codes of `ouro -p`: `0` done, `1` failed or not allowed to make a change, `130` stopped with Ctrl+C.

## Output for programs

`ouro -p "task" --output-format json` prints one JSON object on standard output, on a single line. Everything else goes to standard error.

```json
{
  "type": "result",
  "status": "done",
  "exit_code": 0,
  "answer": "Fixed the date calculation in invoice.py.",
  "error": null,
  "refused": [],
  "files_changed": ["invoice.py", "tests/test_invoice.py"],
  "proof": {"proven": true, "kind": "fix", "command": "python -m pytest tests/test_invoice.py", "...": "..."},
  "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
  "usage": {"model_calls": 9, "tool_calls": 8, "prompt_tokens": 41200, "completion_tokens": 1300, "cost": null, "seconds": 38.2}
}
```

| Field | Meaning |
|---|---|
| `status` | `done`, `failed`, `refused` (it needed a permission nobody could give) or `stopped` |
| `refused` | The tools that weren't allowed. Allow them with [rules](permissions.md#rules) or, in projects you trust, `--yes` |
| `files_changed` | Files changed with Ouro's file tools; what commands changed is not in it |
| `proof` | The [proof](proofs.md), or `null` if there is none. Check `proven`: `false` means the test was never shown to pass |

With `--output-format stream-json` there is one object per line while Ouro works, with the `type` `text`, `tool_call`, `tool_result`, `info` or `error`. The last line is the `result` object from above.

In both formats nobody is asked anything, even in a terminal: what isn't allowed is refused.

## Troubleshooting

Start with `ouro --doctor`: it finds most problems and says how to fix them.

**`401 Unauthorized`:** check that the right key for your backend is in `.env` and that no old `OPENAI_API_KEY` system variable is overriding it. Restart after editing `.env`.

**`Model ... is not available`:** the key can't use that `MODEL_ID`. Ask the provider which models your key can use and set one in `.env`.

**`needs payment or credit`:** the provider wants credit on the account before it answers (HTTP 402).

**`429 queue_exceeded`:** the provider's free tier is busy. Wait 30 seconds and retry, or set a smaller `MODEL_ID`.
