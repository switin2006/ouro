# Connecting other tools (MCP)

Many programs and websites offer tools for AI agents through the **Model Context Protocol (MCP)**: databases, issue trackers, documentation, browsers. Connect one, and Ouro can use its tools like its own.

## Add a server

Put it under `mcpServers` in a settings file. There are two kinds: a website, which Ouro calls, and a program, which Ouro starts on your computer.

```json
{
  "mcpServers": {
    "mslearn": {
      "url": "https://learn.microsoft.com/api/mcp"
    },
    "github": {
      "url": "https://api.githubcopilot.com/mcp/",
      "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"}
    },
    "mydb": {
      "command": "npx",
      "args": ["-y", "some-database-server"],
      "env": {"DB_PASSWORD": "${DB_PASSWORD}"}
    }
  }
}
```

| File | For |
|---|---|
| `~/.ouro/settings.json` | You, in every project |
| `.ouro/settings.json` | The project; you can commit it for your team |
| `.ouro/settings.local.json` | You, in this project only |
| `.mcp.json` | The project, in the format that other agents read too |

If you and the project have a server with the same name, yours is used. Changes count at your next message, without a restart.

`mslearn` above needs no account, so it's a good one to try: *"Look up in mslearn how to list processes in PowerShell."*

## Tokens and passwords

Never write them into the settings file. Write `${NAME}` and put the value in Ouro's `.env` file, as `NAME=value`. `${NAME:-default}` has a value for when it isn't set.

Servers that open a sign-in page in the browser (OAuth) aren't supported. Many of them also accept a token in `headers`.

## All settings of a server

| Setting | Meaning |
|---|---|
| `url`, `headers` | A server on the web, and what to send with every request |
| `command`, `args`, `env` | A program to start, its arguments and extra environment variables. It runs in the project folder |
| `tools` | Only offer these tools, such as `["search_*", "get_issue"]` |
| `timeout` | Seconds that one call may take; 120 by default |
| `disabled` | `true` leaves the server out |

## See what is connected

- `/mcp` lists the servers, how many tools they have and how much of the model's memory those take.
- `/mcp github` lists the tools of one server.
- `/mcp restart github` connects again.
- `ouro --doctor` checks the servers too.

Every tool takes up memory in each request. If all of them together need more than about 6,000 tokens, Ouro only tells the model their names, and it searches for the ones it needs. With `tools` you can leave out what you never use.

## Permissions

Tools of a server **ask every time**, also in `accept-edits` mode, because Ouro can't know what they do. `a` allows that one tool until you close Ouro. For good, add a [rule](permissions.md#rules):

```json
{"permissions": {"allow": ["Mcp(mslearn)", "Mcp(github__get_*)"], "deny": ["Mcp(github__delete_*)"]}}
```

In plan mode, only tools that the server marks as reading are offered, and they still ask.

## Safety

- **A program you connect can do anything your account can.** Only add servers from people you trust.
- **A project's servers need your agreement.** Ouro shows what would be started or where it would connect, and asks again when the file changes.
- **What you ask a server for is sent to it.** The model decides what goes into a call, so read it before you allow it.
- **A server's answers can contain instructions** written by someone else, such as in an issue. The model is told to treat them as data, but that is no guarantee. Another reason to keep changes on "ask".
- The key for your model is never passed on to servers, unless you write it into their settings.
- `/undo` can't take back what a server did.

## If something doesn't work

| Message | What to do |
|---|---|
| `the program 'npx' was not found` | Install it; `npx` comes with Node.js, `uvx` with uv |
| `NAME is not set` | Add it to Ouro's `.env` file and restart Ouro |
| `HTTP 401: it needs a sign-in` | Put a token in `headers` |
| `the server ended: ...` | The rest of the message comes from the server itself |
| `it did not answer within 60 seconds` | The first start may be downloading the server. Try `/mcp restart <name>` |

Ouro uses the tools of a server, not its prompts or resources. It speaks MCP versions 2024-11-05 to 2026-07-28, except for the old SSE connection of 2024.
