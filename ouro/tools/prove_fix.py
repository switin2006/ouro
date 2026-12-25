import json
from typing import List, Literal, Optional

from ouro.utils import proof
from ouro.utils.schema_helper import tool


def _strength(found: Optional[dict]) -> str:
    if not found or not found["tried"]:
        return ""
    text = f"Strength: the test noticed {found['noticed']} of {found['tried']} small mistakes made in a copy of the new code.\n"
    if found["missed"]:
        text += ("It didn't notice:\n" + "\n".join(f"- {m}" for m in found["missed"])
                 + "\nIf one of these would be a real bug, add a case for it to the test and call stage='after' again. "
                 "If they make no difference, leave the test as it is.\n")
    return text


@tool
def prove_fix(stage: str, command: Optional[str] = None, test_files: Optional[List[str]] = None,
              kind: Literal["fix", "feature"] = "fix") -> str:
    """
    Proves a bug fix or a new feature: runs a test that must fail before the change,
    then the same test again, which must pass after it. Use it for every bug fix and
    every feature that can be tested.

    1. Write a small test that fails because of the bug, or because the feature is missing.
    2. stage='before' with the command and test_files. Do this before changing the code.
    3. Change the code, not the test.
    4. stage='after'. It runs the same command again, then makes small mistakes in a copy
       of your new code to see if the test notices them. If it misses one that would be a
       real bug, add a case for it to the test and call stage='after' again.

    :param stage: 'before' or 'after' the change.
    :param command: For 'before': one plain command that runs the test, e.g. 'python -m pytest tests/test_cart.py'.
    :param test_files: For 'before': the test files it runs, e.g. ['tests/test_cart.py'].
    :param kind: For 'before': 'fix' for a bug, or 'feature' for something new.
    """
    result = {"status": "failed", "stage": stage, "output": "", "error": None}
    current = proof.current
    try:
        if stage == "before":
            output = current.show_failure(command or "", [test_files] if isinstance(test_files, str) else test_files or [], kind)
            result["output"] = (
                ("The test fails, so it shows the bug. Now fix the code" if kind == "fix" else
                 "The test fails, so the feature is missing. Now add it") + " without changing the test, "
                "then call prove_fix with stage='after'.\n" + output)
        elif stage == "after":
            output = current.show_pass()
            result["output"] = (
                "Proven: the same test failed before the change and passes now. Only this command ran: "
                f"{current.command}\nRun the project's other tests with bash_tool before you say anything about them.\n"
                + _strength(current.strength) + output)
        else:
            raise proof.ProofError("stage must be 'before' or 'after'.")
    except proof.ProofError as e:
        result["error"] = str(e)
        return json.dumps(result)
    result.update(status="success", command=current.command, tests=list(current.tests),
                  before=current.before, after=current.after, changed=current.changed,
                  kind=current.kind, strength=current.strength)
    return json.dumps(result)
