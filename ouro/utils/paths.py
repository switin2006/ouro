"""
Where Ouro keeps its settings and logs.

In a copy of the repository that is the repository folder. After
`pip install` it is the .ouro folder in the user's home directory, because
the installed package is not a place for personal files.
"""
import hashlib
import os
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent
_parent = PACKAGE.parent
IS_REPOSITORY = (_parent / "pyproject.toml").is_file() and (_parent / "eval").is_dir()
HOME = Path(os.getenv("OURO_HOME") or Path.home() / ".ouro")
DATA = _parent if IS_REPOSITORY else HOME
ENV_FILE = DATA / ".env"


def project_id() -> str:
    """A short name for the current project folder, used for files kept about it."""
    project = os.path.normcase(os.path.realpath(os.getcwd()))
    return hashlib.sha256(project.encode("utf-8")).hexdigest()[:16]
