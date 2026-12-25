import json

from ouro.utils import extend
from ouro.utils.schema_helper import tool
from ouro.utils.secure_fs import SecurityError


@tool
def use_skill(name: str, file: str = "") -> str:
    """
    Reads a skill: instructions for a certain kind of work. Your instructions list
    the skills there are. Read a skill before you start work that fits it.

    :param name: The skill's name.
    :param file: Another file from the skill's folder, if the skill mentions one.
    """
    def fail(message: str) -> str:
        return json.dumps({"status": "failed", "error": message, "output": message})

    skills, _ = extend.find("skills")
    skill = skills.get(str(name).strip().lower())
    if skill is None:
        return fail(f"There is no skill {name!r}. Available: {', '.join(skills) or 'none'}.")
    if file:
        try:
            return json.dumps({"status": "success", "output": extend.read_skill_file(skill, file)})
        except (OSError, SecurityError) as e:
            return fail(f"Could not read {file!r}: {e}")
    others = extend.skill_files(skill)
    output = skill.text
    if others:
        output += (f"\n\nOther files in this skill's folder ({skill.path.parent}): {', '.join(others)}\n"
                   "Read one with use_skill and its file parameter.")
    return json.dumps({"status": "success", "output": output})
