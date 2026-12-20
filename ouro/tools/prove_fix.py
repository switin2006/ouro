import json
from typing import List, Optional

from ouro.utils import proof
from ouro.utils.schema_helper import tool


@tool
def prove_fix(stage: str, command: Optional[str] = None, test_files: Optional[List[str]] = None) -> str:
    """
    Proves a bug fix: runs a test that must fail before the fix, then the same
    test again, which must pass after it. Use it for every bug fix that can be tested.

    1. Write a small test that fails because of the bug, or pick an existing one.
    2. stage='before' with the command and test_files. Do this before changing the code.
    3. Fix the code. Don't change the test any more.
    4. stage='after'. It runs exactly the same command again and nothing else.

    :param stage: 'before' or 'after' the fix.
    :param command: For 'before': one plain command that runs the test, e.g. 'python -m pytest tests/test_cart.py'.
    :param test_files: For 'before': the test files it runs, e.g. ['tests/test_cart.py'].
    """
    result = {"status": "failed", "stage": stage, "output": "", "error": None}
    current = proof.current
    try:
        if stage == "before":
            output = current.show_failure(command or "", [test_files] if isinstance(test_files, str) else test_files or [])
            result["output"] = (
                "The test fails, so it shows the bug. Now fix the code without changing the test, "
                "then call prove_fix with stage='after'.\n" + output)
        elif stage == "after":
            output = current.show_pass()
            result["output"] = (
                "Proven: the same test failed before the fix and passes now. Only this command ran: "
                f"{current.command}\nRun the project's other tests with bash_tool before you say anything about them.\n" + output)
        else:
            raise proof.ProofError("stage must be 'before' or 'after'.")
    except proof.ProofError as e:
        result["error"] = str(e)
        return json.dumps(result)
    result.update(status="success", command=current.command, tests=list(current.tests),
                  before=current.before, after=current.after, changed=current.changed)
    return json.dumps(result)
