import subprocess
import os
import json
from typing import Optional
from ouro.utils.schema_helper import tool
from ouro.utils.secure_fs import resolve_path, SecurityError
from ouro.utils.config import Config
from ouro.utils.stop import run

@tool
def bash_tool(command: str, workdir: Optional[str] = None, timeout: int = Config.BASH_TIMEOUT_MS) -> str:
    """
    Runs a shell command in the project and returns its exit code, stdout and stderr.
    Long output is shortened to its start and end, so prefer focused commands
    (e.g. run one test file, or pipe through head/tail/grep).
    Commands get no keyboard input, and everything they started ends with them.

    :param command: The shell command to execute.
    :param workdir: Optional relative path to the working directory.
    :param timeout: Timeout in milliseconds.
    """
    # 1. Prepare the structure
    result = {
        "stdout": "",
        "stderr": "",
        "exit_code": -1,
        "error": None
    }

    # 2. Security & Path Resolution
    try:
        target_dir = resolve_path(workdir) if workdir else resolve_path(".")
        if not os.path.exists(target_dir):
            result["error"] = f"Directory not found: {workdir or '.'}"
            return json.dumps(result)
    except SecurityError as e:
        result["error"] = f"Security Violation: {str(e)}"
        return json.dumps(result)

    # 3. Execution
    timeout_sec = timeout / 1000.0
    try:
        process = run(
            command,
            timeout=timeout_sec,
            shell=True,
            cwd=target_dir,
            executable="/bin/bash" if os.name != 'nt' else None
        )
        
        result["stdout"] = process.stdout.strip() if process.stdout else ""
        result["stderr"] = process.stderr.strip() if process.stderr else ""
        result["exit_code"] = process.returncode

    except subprocess.TimeoutExpired:
        result["error"] = "Command timed out"
        result["stderr"] = f"Execution exceeded {timeout}ms"
        
    except Exception as e:
        result["error"] = str(e)

    # 4. Return JSON String
    return json.dumps(result)