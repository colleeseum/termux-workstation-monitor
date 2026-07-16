from __future__ import annotations

import pytest

import workstation_monitor.cli as cli


def test_help_lists_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])

    assert exc.value.code == 0
    output = capsys.readouterr().out
    assert "Commands:" in output
    assert "start [--silent] [message]" in output
    assert "restart [message]" in output
    assert "notification status|true|false|test [message]" in output
    assert "config show|path|edit|reset" in output


def test_help_command_lists_commands(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["help"]) == 0

    output = capsys.readouterr().out
    assert "Commands:" in output
    assert "workstation-monitor start --silent" in output
