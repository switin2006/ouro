"""
System prompts, stored as data in variants/<id>/prompts.json.

Every persona shares one core: who Ouro is, how it works on code, and how to
use its tools. Each persona then adds a short focus section. OURO_VARIANT
picks the version to use; v000 is the original.
"""
import json
import os
import re
from pathlib import Path

from ouro.utils.secure_fs import SecurityError, resolve_path

VARIANTS_DIR = Path(__file__).resolve().parent.parent / "variants"
DEFAULT_VARIANT = "v000"
PARTS = ("core", "coder", "debugger", "default")
MAX_CHARS = 6_000       # all parts together; v000 has about 3,300


def check_prompts(data) -> None:
    """Raise ValueError unless `data` is a complete, reasonably sized set of prompts."""
    if not isinstance(data, dict) or set(data) != set(PARTS):
        raise ValueError(f"prompts must have exactly these parts: {', '.join(PARTS)}")
    if not all(isinstance(text, str) and text.strip() for text in data.values()):
        raise ValueError("every prompt part must be non-empty text")
    size = sum(len(text) for text in data.values())
    if size > MAX_CHARS:
        raise ValueError(f"prompts are {size} characters long; the limit is {MAX_CHARS}")


def variant_file(variant: str) -> Path:
    if not re.fullmatch(r"v\d{3,}", variant):
        raise ValueError(f"'{variant}' is not a variant id; they look like {DEFAULT_VARIANT}")
    return VARIANTS_DIR / variant / "prompts.json"


def load_prompts(variant: str = DEFAULT_VARIANT) -> dict:
    """The prompt parts of a variant, checked."""
    path = variant_file(variant)
    if not path.is_file():
        raise ValueError(f"there is no prompt variant '{variant}' ({path})")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from e
    check_prompts(data)
    return data


_parts = load_prompts(os.getenv("OURO_VARIANT", "").strip() or DEFAULT_VARIANT)
PROMPT_TEMPLATES = {name: _parts["core"] + _parts[name] for name in PARTS if name != "core"}


NOTES_FILE = "AGENTS.md"
MAX_NOTES_CHARS = 8_000


def project_notes() -> str:
    """The project's own instructions for coding agents, or "" if it has none."""
    try:
        # resolve_path refuses a link that leads out of the project
        text = Path(resolve_path(NOTES_FILE)).read_text(encoding="utf-8", errors="replace").strip()
    except (OSError, SecurityError):
        return ""
    if len(text) > MAX_NOTES_CHARS:
        text = text[:MAX_NOTES_CHARS] + f"\n[cut here; read {NOTES_FILE} for the rest]"
    return text


PROOF_RULES = (
    "\n\nPROVING BUG FIXES\n"
    "When you fix a bug, prove it with prove_fix: first a test that fails because of the bug (stage='before'), "
    "then the fix, then the same test passing (stage='after'). Add the test to the project's existing tests, "
    "or create a test file next to them. Afterwards run the other related tests too.\n"
    "The test must check behavior. If that isn't possible here, such as for the look of a page, don't write a test "
    "that only searches the source for your fix: fix it without a proof and say so in your summary."
)


def get_system_prompt(persona: str = "default", proof: bool = False) -> dict:
    """
    The system message for a persona, with the project's notes if it has any.

    Args:
        persona: One of 'coder', 'debugger', 'default'.
        proof:   Add the rules for prove_fix.

    Returns:
        A message dict ready to be prepended to the conversation history.
    """
    content = PROMPT_TEMPLATES.get(persona, PROMPT_TEMPLATES["default"])
    if proof:
        content += PROOF_RULES
    notes = project_notes()
    if notes:
        content += (
            f"\n\nPROJECT NOTES (from {NOTES_FILE})\n"
            "How this project wants to be worked on. The user's own request comes first.\n\n" + notes
        )
    return {
        "role": "system",
        "content": content,
    }
