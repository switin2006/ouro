import difflib
import json
import os

from ouro.utils import file_state
from ouro.utils.schema_helper import tool
from ouro.utils.secure_fs import resolve_path, SecurityError

_MAX_DIFF_CHARS = 6_000


@tool
def edit_file(file_path: str, old_text: str, new_text: str, replace_all: bool = False) -> str:
    """
    Edits an existing file by replacing an exact piece of text.
    Returns a JSON string with the status and a unified diff.

    USAGE RULES:
    1. Read the file first: an edit to a file that wasn't read, or changed since, is refused. old_text must match the file exactly, including indentation.
    2. old_text must occur exactly once unless replace_all is true. Include
       surrounding lines to make it unique.
    3. To create a new file or rewrite a whole file, use write_file instead.

    :param file_path: Relative path to the file to edit.
    :param old_text: The exact text to find in the file.
    :param new_text: The text to put in its place. Use an empty string to delete old_text.
    :param replace_all: Replace every occurrence instead of requiring exactly one.
    """
    result = {
        "status": "failed",
        "output": "",
        "error": None,
        "path": file_path,
        "diff": "",
        "replacements": 0,
    }

    def fail(message: str) -> str:
        result["error"] = message
        result["output"] = message
        return json.dumps(result)

    try:
        full_path = resolve_path(file_path)
    except SecurityError as e:
        return fail(f"Security check failed: {e}")

    if not os.path.isfile(full_path):
        return fail(f"File not found: {file_path}. Use write_file to create a new file.")
    if not old_text:
        return fail("old_text cannot be empty. Use write_file to create or rewrite a whole file.")
    if old_text == new_text:
        return fail("old_text and new_text are identical; nothing to change.")

    try:
        # newline="" keeps the file's own line endings (LF or CRLF) intact
        with open(full_path, "r", encoding="utf-8", newline="") as f:
            original = f.read()
    except UnicodeDecodeError:
        return fail(f"{file_path} is not a UTF-8 text file.")
    except OSError as e:
        return fail(f"Failed to read file: {e}")

    # Models usually send LF; match against CRLF files too.
    uses_crlf = "\r\n" in original
    if uses_crlf and "\r\n" not in old_text:
        old_text = old_text.replace("\n", "\r\n")
        new_text = new_text.replace("\n", "\r\n")

    count = original.count(old_text)
    if count == 0:
        return fail(
            f"old_text was not found in {file_path}. Read the file again and copy the text exactly, "
            "including indentation."
        )
    if count > 1 and not replace_all:
        return fail(
            f"old_text occurs {count} times in {file_path}. Add surrounding lines to make it unique, "
            "or set replace_all to true."
        )

    updated = original.replace(old_text, new_text) if replace_all else original.replace(old_text, new_text, 1)

    try:
        with open(full_path, "w", encoding="utf-8", newline="") as f:
            f.write(updated)
    except OSError as e:
        return fail(f"Failed to write file: {e}")

    diff = "".join(
        difflib.unified_diff(
            original.replace("\r\n", "\n").splitlines(keepends=True),
            updated.replace("\r\n", "\n").splitlines(keepends=True),
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
        )
    )
    if len(diff) > _MAX_DIFF_CHARS:
        diff = diff[:_MAX_DIFF_CHARS] + "\n...[diff truncated]"

    replaced = count if replace_all else 1
    file_state.seen(full_path)
    result["status"] = "success"
    result["replacements"] = replaced
    result["diff"] = diff or "No changes made."
    result["output"] = f"Replaced {replaced} occurrence(s) in {file_path}.\n{diff}"
    return json.dumps(result)
