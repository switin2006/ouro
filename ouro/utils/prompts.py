"""
System prompts, stored as data in variants/<id>/prompts.json.

Three roles share one core: who Ouro is, how to find things, safety and
style. The main agent and `general` subagents add how to work on code;
`explore` subagents only search and read. OURO_VARIANT picks the version to
use; v001 is the current one.
"""
import json
import os
import re
from pathlib import Path

from ouro.utils import extend, mcp, notes, plans, repo_map
from ouro.utils.secure_fs import SecurityError, resolve_path

VARIANTS_DIR = Path(__file__).resolve().parent.parent / "variants"
DEFAULT_VARIANT = "v001"
PARTS = ("core", "work", "main", "general", "explore")
MAX_CHARS = 6_000       # all parts together; v001 has about 3,700
ROLES = {"main": ("core", "work", "main"), "general": ("core", "work", "general"), "explore": ("core", "explore")}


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
PROMPT_TEMPLATES = {role: "".join(_parts[part] for part in parts) for role, parts in ROLES.items()}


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
    "\n\nPROVING YOUR WORK\n"
    "When you fix a bug or add a feature, prove it with prove_fix: first a test that fails because of the bug or the "
    "missing feature (stage='before', and kind='feature' for a feature), then the change, then the same test passing "
    "(stage='after'). Add the test to the project's existing tests, "
    "or create a test file next to them. Afterwards run the other related tests too.\n"
    "The test must check behavior. If that isn't possible here, such as for the look of a page, don't write a test "
    "that only searches the source for your fix: make the change without a proof and say so in your summary."
)


PLAN_RULES = (
    "\n\nPLAN MODE IS ON\n"
    "The user wants a plan before anything changes. Explore with the read and search tools (and explore subagents for "
    "wide searches), then call exit_plan_mode with a concrete plan: what you'll change in which files, in what order, "
    "and how you'll check it. You can't change files or run commands until the user accepts the plan. "
    "If the request is only a question, just answer it."
)


def get_system_prompt(role: str = "main", proof: bool = False, plan: bool = False) -> dict:
    """
    The system message for a role, with the project map, remembered notes and the project's own.

    Args:
        role:    'main', or a subagent's type: 'general' or 'explore'.
        proof:   Add the rules for prove_fix.
        plan:    Plan mode is on.

    Returns:
        A message dict ready to be prepended to the conversation history.
    """
    content = PROMPT_TEMPLATES[role]
    if proof:
        content += PROOF_RULES
    if plan:
        content += PLAN_RULES
    elif role == "main":
        content += plans.for_prompt()
    content += extend.for_prompt(role)
    if role != "explore":
        content += mcp.for_prompt()
    content += repo_map.for_prompt()
    content += notes.for_prompt()
    from_project = project_notes()
    if from_project:
        content += (
            f"\n\nPROJECT NOTES (from {NOTES_FILE})\n"
            "How this project wants to be worked on. The user's own request comes first.\n\n" + from_project
        )
    return {
        "role": "system",
        "content": content,
    }
