import json

from ouro.utils import repo_map as project_map
from ouro.utils.schema_helper import tool
from ouro.utils.secure_fs import SecurityError


@tool
def repo_map(path: str = ".") -> str:
    """
    Lists the files in a folder with the functions and classes each one defines,
    with line numbers. The most used files come first. Use it to find your way
    around code you don't know; use grep_tool to find a specific name or text.

    :param path: A folder or file, relative to the project. "." is the whole project.
    """
    try:
        return json.dumps({"status": "success", "output": project_map.detail(path)})
    except (SecurityError, OSError) as e:
        return json.dumps({"status": "failed", "error": str(e)})
