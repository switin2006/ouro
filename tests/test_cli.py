"""Tests for what the terminal shows."""
import json

import pytest

from ouro import cli


def shown(result):
    with cli.console.capture() as out:
        cli.print_tool_result_summary("bash_tool", json.dumps(result))
    return out.get()


@pytest.mark.parametrize("result, expected", [
    ({"stdout": "", "stderr": "", "exit_code": 0, "error": None}, "✓ exit code 0"),
    ({"stdout": "1 failed", "stderr": "", "exit_code": 1, "error": None}, "✗ exit code 1"),
    ({"exit_code": -1, "error": "Command timed out"}, "Command timed out"),
    ({"status": "failed", "error": "[bold]odd[/bold]"}, "[bold]odd[/bold]"),
    ({"status": "success"}, "✓ done"),
])
def test_result_badge(result, expected):
    assert expected in shown(result)


def test_tool_call_stays_on_one_line():
    with cli.console.capture() as out:
        cli.print_tool_call("edit_file", {"old_text": "def f():\n    pass\n" * 9})
    assert len(out.get().strip().splitlines()) == 1
