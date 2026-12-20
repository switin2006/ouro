import json
from typing import List
from ouro.utils.schema_helper import tool


@tool
def question_tool(questions: List[str]) -> str:
    """
    Asks the user one or more questions and returns their answers.

    Only use this when a decision truly needs the user (for example, two valid
    designs with different trade-offs). Otherwise make a reasonable assumption,
    say what it is, and continue.

    :param questions: The questions to ask the user.
    """
    from ouro.tool_registry import ask_user  # lazy: tool_registry imports this module

    result = {"status": "failed", "output": "", "answers": [], "error": None}

    if not questions:
        result["error"] = "Provide at least one question to ask."
        return json.dumps(result)

    try:
        answers = ask_user(list(questions))
    except Exception as e:
        result["error"] = f"Error gathering user input: {e}"
        return json.dumps(result)

    if answers is None:
        result["status"] = "success"
        result["output"] = (
            "No user is available to answer. Make a reasonable assumption, "
            "state it in your final summary, and continue."
        )
        return json.dumps(result)

    pairs = []
    for i, q in enumerate(questions):
        ans = answers[i] if i < len(answers) and answers[i] else "(no answer)"
        pairs.append(f"Q: {q}\nA: {ans}")
    result["status"] = "success"
    result["answers"] = answers
    result["output"] = "The user answered:\n" + "\n".join(pairs)
    return json.dumps(result)
