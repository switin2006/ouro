import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Point the file-tool sandbox at a fresh temporary project folder."""
    import pathlib
    from ouro.utils import secure_fs

    root = pathlib.Path(tmp_path).resolve()
    monkeypatch.setattr(secure_fs, "PROJECT_ROOT", root)
    monkeypatch.chdir(root)
    return root


@pytest.fixture(autouse=True)
def no_run_logs(monkeypatch):
    """Tests never write run logs or conversations into the repo; a test can point them elsewhere."""
    from ouro.utils.config import Config

    monkeypatch.setattr(Config, "RUN_LOG_DIR", "off")
    monkeypatch.setattr(Config, "SESSION_DIR", "off")
    from ouro import session

    session.new_conversation()


@pytest.fixture(autouse=True)
def default_permissions(monkeypatch, tmp_path_factory):
    """Every test starts in default mode, without the user's own settings file."""
    from ouro import permissions

    monkeypatch.setattr(permissions, "DATA", tmp_path_factory.mktemp("no-home"))
    permissions.set_mode("default")
    yield
    permissions.set_mode("default")


@pytest.fixture(autouse=True)
def no_notes(monkeypatch, tmp_path_factory):
    """Tests never read or write the user's own notes and plans."""
    from ouro.utils import extend, notes, plans

    monkeypatch.setattr(notes, "DATA", tmp_path_factory.mktemp("notes"))
    monkeypatch.setattr(extend, "BUILT_IN", tmp_path_factory.mktemp("built-in"))
    monkeypatch.setattr(extend, "DATA", tmp_path_factory.mktemp("extend"))
    monkeypatch.setattr(plans, "DATA", tmp_path_factory.mktemp("plans"))
    plans.clear()


@pytest.fixture(autouse=True)
def no_servers():
    """No MCP server outlives its test."""
    from ouro.utils import mcp

    yield
    if mcp.servers():
        mcp.close_all()
