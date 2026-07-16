from __future__ import annotations

import csv
import signal
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import workstation_monitor.cli as cli


class FakePopen:
    def __init__(self, pid: int) -> None:
        self.pid = pid


class FakeProcessTable:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_pid = 1000
        self.alive: set[int] = set()
        self.commands: dict[int, list[str]] = {}

    def popen(self, args: list[str], **kwargs: object) -> FakePopen:
        with self._lock:
            self._next_pid += 1
            pid = self._next_pid
            self.alive.add(pid)
            self.commands[pid] = args
        return FakePopen(pid)

    def pid_running(self, pid: int) -> bool:
        with self._lock:
            return pid in self.alive

    def process_is_monitor_run(self, pid: int) -> bool:
        with self._lock:
            command = self.commands.get(pid, [])
            return pid in self.alive and "run" in command and "workstation_monitor" in command

    def kill(self, pid: int, sig: int) -> None:
        with self._lock:
            if pid not in self.alive:
                raise ProcessLookupError(pid)
            if sig in {signal.SIGTERM, signal.SIGKILL}:
                self.alive.remove(pid)


@pytest.fixture()
def lifecycle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeProcessTable:
    log_dir = tmp_path / "logs"
    config_dir = tmp_path / "config"
    monkeypatch.setattr(cli, "HOME", tmp_path)
    monkeypatch.setattr(cli, "LOG_DIR", log_dir)
    monkeypatch.setattr(cli, "CONFIG_DIR", config_dir)
    monkeypatch.setattr(cli, "CONFIG_FILE", config_dir / "config.toml")
    monkeypatch.setattr(cli, "RUNTIME_FILE", log_dir / "runtime.json")
    monkeypatch.setattr(cli, "PID_FILE", log_dir / "monitor.pid")
    monkeypatch.setattr(cli, "LOCK_FILE", log_dir / "monitor.lock")
    monkeypatch.setattr(cli, "CSV_FILE", log_dir / "metrics.csv")
    monkeypatch.setattr(cli, "EVENTS_FILE", log_dir / "events.log")
    monkeypatch.setattr(cli, "SNAPSHOTS_FILE", log_dir / "snapshots.log")
    monkeypatch.setattr(cli, "OUT_FILE", log_dir / "monitor.out")
    monkeypatch.setattr(cli, "ERR_FILE", log_dir / "monitor.err")

    table = FakeProcessTable()
    monkeypatch.setattr(cli.subprocess, "Popen", table.popen)
    monkeypatch.setattr(cli, "pid_running", table.pid_running)
    monkeypatch.setattr(cli, "process_is_monitor_run", table.process_is_monitor_run)
    monkeypatch.setattr(cli.os, "kill", table.kill)
    monkeypatch.setattr(cli.time, "sleep", lambda seconds: None)
    return table


def pid_file() -> int:
    return int(cli.PID_FILE.read_text().strip())


def event_messages() -> list[str]:
    with cli.EVENTS_FILE.open(newline="") as fh:
        return [row[1] for row in csv.reader(fh)]


def test_first_start_starts_one_collector(lifecycle: FakeProcessTable, capsys: pytest.CaptureFixture[str]) -> None:
    cli.start_monitor("boot")

    assert len(lifecycle.commands) == 1
    assert pid_file() == 1001
    assert lifecycle.alive == {1001}
    assert "Monitor started as PID 1001" in capsys.readouterr().out
    assert event_messages() == ["monitor start: boot"]


def test_repeated_start_preserves_same_pid(lifecycle: FakeProcessTable, capsys: pytest.CaptureFixture[str]) -> None:
    cli.start_monitor("first")
    first_pid = pid_file()
    cli.start_monitor("second")

    assert pid_file() == first_pid
    assert lifecycle.alive == {first_pid}
    assert len(lifecycle.commands) == 1
    assert f"Monitor already running as PID {first_pid}" in capsys.readouterr().out


def test_silent_repeated_start_prints_nothing(lifecycle: FakeProcessTable, capsys: pytest.CaptureFixture[str]) -> None:
    cli.start_monitor("first")
    capsys.readouterr()

    cli.start_monitor("second", silent=True)

    assert pid_file() == 1001
    assert lifecycle.alive == {1001}
    assert len(lifecycle.commands) == 1
    assert capsys.readouterr().out == ""


def test_parse_start_args_extracts_silent_flag() -> None:
    assert cli.parse_start_args(["--silent", "system", "start"]) == ("system start", True)
    assert cli.parse_start_args(["system", "start"]) == ("system start", False)


def test_concurrent_starts_produce_exactly_one_collector(lifecycle: FakeProcessTable) -> None:
    ready = threading.Barrier(8)

    def start() -> None:
        ready.wait()
        cli.start_monitor("shell startup")

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: start(), range(8)))

    assert len(lifecycle.commands) == 1
    assert lifecycle.alive == {1001}
    assert pid_file() == 1001


def test_restart_changes_pid(lifecycle: FakeProcessTable, capsys: pytest.CaptureFixture[str]) -> None:
    cli.start_monitor("initial")
    previous = pid_file()
    cli.restart_monitor("fan enabled")

    assert previous == 1001
    assert pid_file() == 1002
    assert lifecycle.alive == {1002}
    assert len(lifecycle.commands) == 2
    assert "previous PID: 1001; new PID: 1002" in capsys.readouterr().out
    assert "monitor restart from PID 1001 to PID 1002: fan enabled" in event_messages()


def test_stop_removes_collector(lifecycle: FakeProcessTable, capsys: pytest.CaptureFixture[str]) -> None:
    cli.start_monitor("initial")
    cli.stop_monitor("end of session")

    assert lifecycle.alive == set()
    assert not cli.PID_FILE.exists()
    assert "Monitor stopped" in capsys.readouterr().out
    assert "monitor stop: end of session" in event_messages()


def test_stop_when_not_running_is_successful(lifecycle: FakeProcessTable, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.stop_monitor("nothing to stop") is None

    assert "Monitor is not running" in capsys.readouterr().out
    assert not cli.EVENTS_FILE.exists()


def test_stale_pid_file_is_repaired_safely(lifecycle: FakeProcessTable) -> None:
    cli.ensure_layout()
    cli.PID_FILE.write_text("9999\n")

    cli.start_monitor("after stale")

    assert pid_file() == 1001
    assert lifecycle.alive == {1001}
    assert event_messages() == ["monitor start: after stale"]


def test_malformed_pid_file_is_repaired_safely(lifecycle: FakeProcessTable) -> None:
    cli.ensure_layout()
    cli.PID_FILE.write_text("not-a-pid\n")

    cli.start_monitor("after malformed")

    assert pid_file() == 1001
    assert lifecycle.alive == {1001}
    assert event_messages() == ["monitor start: after malformed"]


def test_reused_pid_file_is_repaired_safely(lifecycle: FakeProcessTable) -> None:
    cli.ensure_layout()
    lifecycle.alive.add(4242)
    lifecycle.commands[4242] = ["python", "-m", "not_the_monitor", "run"]
    cli.PID_FILE.write_text("4242\n")

    cli.start_monitor("after reused pid")

    assert pid_file() == 1001
    assert lifecycle.alive == {4242, 1001}
    assert event_messages() == ["monitor start: after reused pid"]


def test_start_events_are_not_duplicated_by_idempotent_calls(lifecycle: FakeProcessTable) -> None:
    cli.start_monitor("one")
    cli.start_monitor("two")
    cli.start_monitor("three")

    assert event_messages() == ["monitor start: one"]


def test_collector_removes_pid_file_only_when_it_owns_it(lifecycle: FakeProcessTable) -> None:
    cli.ensure_layout()
    cli.PID_FILE.write_text("2000\n")

    cli.remove_pid_if_owned(1000)
    assert pid_file() == 2000

    cli.remove_pid_if_owned(2000)
    assert not cli.PID_FILE.exists()
