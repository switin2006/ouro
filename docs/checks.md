# Automatic checks

Right after Ouro changes a file, the file is checked. If the change broke something, Ouro sees it together with the result of its edit and can fix it at once, and you see it under the diff:

```
    ⚠ line 12: undefined name 'fmean'
```

If a file still has such a problem when Ouro wants to finish, it is reminded once.

## Built in

| Files | Checked for | Needs |
|---|---|---|
| Python | Syntax, and names that don't exist | nothing |
| JSON, TOML | Syntax (TOML from Python 3.11) | nothing |
| JavaScript (`.js`, `.mjs`, `.cjs`) | Syntax | `node` |
| Go | Syntax | `gofmt` |
| PHP | Syntax | `php` |

- These checks read your code and **never run it**.
- Problems that were there before your request are left out, and so is style, such as unused imports.
- Python is checked with the Python version Ouro runs on.
- Only changes by Ouro's file tools are checked, not what a command changes.

## Your own checks

Add commands to `.ouro/settings.json`, for the files they are for:

```json
{
  "checks": {
    "*.py": "ruff check {file}",
    "src/*.ts": "npx tsc --noEmit"
  }
}
```

- `{file}` becomes the changed file. A command that fails is a problem, and Ouro sees the start of its output.
- They run after **every** change to a matching file, for at most 60 seconds, so pick fast ones and keep the full test suite out.
- They run without asking each time, once you [trust the file](permissions.md#trusting-a-projects-settings). Deny rules still apply.
- Files with unusual characters in their name are skipped, so a name can't be mistaken for a command.

`"checks": false` in a settings file turns all checks off for the project; `OURO_CHECKS=off` in `.env` does so everywhere.
