# Memory and context

What Ouro knows when it works on your request, and how you can change it.

## Long conversations

A model can only take in so much text at once. When the conversation fills 80% of that space, Ouro has the older part **summarized** and keeps the newest part word for word. The line below the prompt shows how full it is.

- The summary keeps your requests and corrections, what was changed, what was found, the decisions and what is left.
- `/compact` summarizes right away and shows you the result.
- The full conversation is kept on your computer, so `/rewind` can still go back to any message of the session, and `ouro --continue` goes on with the summary.
- If a summary fails, nothing is lost: Ouro shortens the oldest steps instead.
- A summary can leave out details. For something Ouro must never forget, use a note.

Set `OURO_CONTEXT_LIMIT` to your model's window; see [Configuration](configuration.md).

## Notes

| Where | For | Who writes it |
|---|---|---|
| `AGENTS.md` in the project | Everyone who works on the project; commit it | You |
| Project notes | You, in this project | You, or Ouro if you allow it |
| Personal notes | You, in every project | You, or Ouro if you allow it |

```
/remember run the tests with make test
/remember personal keep answers short
/memory                      show all notes and where the files are
/memory forget 2             remove project note 2
/memory forget personal 1    remove personal note 1
```

You can also just say "remember that ...". Ouro then asks before it saves anything, because a note reaches every later conversation. To never be asked, add the rule `"deny": ["Remember"]`; see [Permissions](permissions.md).

Project and personal notes are plain text files next to your `.env` file, outside the project, so they don't end up in git. Don't put passwords or keys in them: notes are sent to the model.

## Files with @

| Write | Ouro gets |
|---|---|
| `explain @src/app.py` | The whole file |
| `explain @src/app.py:10-40` | Lines 10 to 40 |
| `what is in @src/` | The files in the folder and what they define |
| `read @"my notes.txt"` | A name with spaces |

Suggestions appear as you type. It works with `ouro -p` too. Up to 24,000 characters are attached per message; Ouro reads the rest itself if it needs it. Hidden files such as `.env`, files outside the project and files under a `Read` deny rule are never attached.

## Project map

Each request starts with a short map of the project: the files that the rest of the code uses most, with the functions and classes they define. It takes about 900 tokens and saves the model a lot of searching. The `repo_map` tool shows any folder in detail, with line numbers.

- Works with Python, JavaScript, TypeScript, Go, Rust, Java, C#, Kotlin, Swift, Ruby, PHP, C and C++. Python files are parsed; the others are matched with patterns, so a definition can be missed.
- Files ignored by git, hidden files and files under a `Read` deny rule are left out. Nothing is run.
- Projects with fewer than 4 code files get no map. Set `OURO_REPO_MAP=off` to turn it off.
