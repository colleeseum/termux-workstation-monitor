from __future__ import annotations

import argparse
import csv
import errno
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import asdict, fields
from datetime import datetime
from pathlib import Path
from textwrap import dedent
from typing import Any

from .collectors import collect_sample as collect_system_sample, run_text
from .models import Sample

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    tomllib = None

VERSION = "1.0.0"
HOME = Path.home()
LOG_DIR = HOME / "logs/workstation-monitor"
CONFIG_DIR = HOME / ".config/workstation-monitor"
CONFIG_FILE = CONFIG_DIR / "config.toml"
RUNTIME_FILE = LOG_DIR / "runtime.json"
PID_FILE = LOG_DIR / "monitor.pid"
LOCK_FILE = LOG_DIR / "monitor.lock"
CSV_FILE = LOG_DIR / "metrics.csv"
EVENTS_FILE = LOG_DIR / "events.log"
SNAPSHOTS_FILE = LOG_DIR / "snapshots.log"
OUT_FILE = LOG_DIR / "monitor.out"
ERR_FILE = LOG_DIR / "monitor.err"

DEFAULT_CONFIG = """# S22 workstation monitor configuration
[monitor]
interval_seconds = 300

[notifications]
enabled = true

[thresholds.cpu_utilization]
warning = 85.0
critical = 95.0
clear_margin = 10.0

[thresholds.memory_available]
warning_mib = 1024
critical_mib = 512
clear_margin_mib = 256

[thresholds.swap_used]
warning_mib = 256
critical_mib = 512
clear_margin_mib = 128

[thresholds.temperature.cpu]
warning_c = 80.0
critical_c = 90.0
clear_margin_c = 3.0

[thresholds.temperature.gpu]
warning_c = 75.0
critical_c = 85.0
clear_margin_c = 3.0

[thresholds.temperature.battery]
warning_c = 42.0
critical_c = 45.0
clear_margin_c = 3.0

[thresholds.temperature.usb]
warning_c = 45.0
critical_c = 50.0
clear_margin_c = 3.0
"""

HELP_TEXT = """\
Commands:
  start [--silent] [message]       Start the collector if it is not already running.
                                   With --silent, print nothing when already running.
  restart [message]                Stop any running collector, then start a new one.
  stop [message]                   Stop the running collector.
  status                           Show monitor status, version, notifications, and recent metrics.
  sample                           Collect one sample and print it as JSON.
  mark|event [message]             Record an event, collect a sample, and write a snapshot.
  snapshot|dump [message]          Write a diagnostic snapshot.
  report                           Print a summary from metrics.csv.
  notification status|true|false|test [message]
                                   Show, enable, disable, or test notifications.
  config show|path|edit|reset      Manage the configuration file.
  help                             Show this help.

Examples:
  workstation-monitor start --silent "shell startup"
  workstation-monitor status
  workstation-monitor restart "fan enabled"
  workstation-monitor stop "end of session"
"""


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def ensure_layout() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_FILE.exists():
        CONFIG_FILE.write_text(DEFAULT_CONFIG)
    if not RUNTIME_FILE.exists():
        RUNTIME_FILE.write_text(json.dumps({"notifications": True, "alerts": {}}, indent=2) + "\n")


def load_config() -> dict[str, Any]:
    ensure_layout()
    if tomllib is None:
        raise RuntimeError("Python 3.11 or newer is required for TOML configuration")
    with CONFIG_FILE.open("rb") as fh:
        return tomllib.load(fh)


def load_runtime() -> dict[str, Any]:
    ensure_layout()
    try:
        data = json.loads(RUNTIME_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        data = {}
    data.setdefault("notifications", True)
    data.setdefault("alerts", {})
    return data


def save_runtime(data: dict[str, Any]) -> None:
    tmp = RUNTIME_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    tmp.replace(RUNTIME_FILE)


def run_text(args: list[str], *, timeout: int = 10) -> str:
    try:
        return subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def log_error(message: str) -> None:
    with ERR_FILE.open("a") as fh:
        fh.write(f"{now()} {message}\n")


def log_event(message: str) -> None:
    with EVENTS_FILE.open("a", newline="") as fh:
        csv.writer(fh).writerow([now(), message])


def notify(title: str, message: str, urgency: str = "normal") -> bool:
    runtime = load_runtime()
    if not runtime.get("notifications", True):
        return False
    executable = shutil.which("notify-send")
    if not executable:
        log_error("notify-send not found")
        return False
    env = os.environ.copy()
    env.setdefault("DISPLAY", ":0")
    try:
        subprocess.run([executable, f"--urgency={urgency}", title, message], env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        return True
    except OSError as exc:
        log_error(f"notification failed: {exc}")
        return False


def collect_sample() -> Sample:
    return collect_system_sample(VERSION, HOME)

def ensure_csv_header() -> None:
    header = [f.name for f in fields(Sample)]
    if CSV_FILE.exists() and CSV_FILE.stat().st_size:
        with CSV_FILE.open(newline="") as fh:
            current = next(csv.reader(fh), [])
        if current != header:
            CSV_FILE.rename(CSV_FILE.with_name(f"metrics.csv.{datetime.now():%Y%m%d-%H%M%S}.old"))
    if not CSV_FILE.exists() or CSV_FILE.stat().st_size == 0:
        with CSV_FILE.open("w", newline="") as fh:
            csv.writer(fh).writerow(header)


def append_sample(sample: Sample) -> None:
    ensure_csv_header()
    with CSV_FILE.open("a", newline="") as fh:
        csv.writer(fh).writerow(asdict(sample).values())


def temp_text(value: int) -> str:
    return "N/A" if value <= 0 else f"{value / 1000:.1f}°C"


def threshold_state(value: float, warning: float, critical: float, *, low_is_bad: bool = False) -> str:
    if low_is_bad:
        if value <= critical: return "critical"
        if value <= warning: return "warning"
    else:
        if value >= critical: return "critical"
        if value >= warning: return "warning"
    return "normal"


def check_alerts(sample: Sample, config: dict[str, Any]) -> None:
    runtime = load_runtime()
    states = runtime.setdefault("alerts", {})
    t = config["thresholds"]
    checks: list[tuple[str, float, float, float, float, bool, str]] = [
        ("cpu utilization", sample.cpu_utilization_pct, t["cpu_utilization"]["warning"], t["cpu_utilization"]["critical"], t["cpu_utilization"]["clear_margin"], False, f"{sample.cpu_utilization_pct:.1f}%"),
        ("memory available", sample.mem_available_kb / 1024, t["memory_available"]["warning_mib"], t["memory_available"]["critical_mib"], t["memory_available"]["clear_margin_mib"], True, f"{sample.mem_available_kb / 1024:.0f} MiB"),
        ("swap used", sample.swap_used_kb / 1024, t["swap_used"]["warning_mib"], t["swap_used"]["critical_mib"], t["swap_used"]["clear_margin_mib"], False, f"{sample.swap_used_kb / 1024:.0f} MiB"),
    ]
    for key, attr in (("cpu temperature", "cpu_max_millic"), ("gpu temperature", "gpu_millic"), ("battery temperature", "battery_millic"), ("usb temperature", "usb_millic")):
        section = t["temperature"][key.split()[0]]
        raw = getattr(sample, attr)
        if raw > 0:
            checks.append((key, raw / 1000, section["warning_c"], section["critical_c"], section["clear_margin_c"], False, temp_text(raw)))

    for name, value, warning, critical, margin, low_is_bad, display in checks:
        previous = states.get(name, "normal")
        current = threshold_state(value, warning, critical, low_is_bad=low_is_bad)
        if previous != "normal" and current == "normal":
            clear = value > warning + margin if low_is_bad else value < warning - margin
            if not clear:
                current = previous
        if current == previous:
            continue
        if current == "normal":
            message = f"{name} recovered: {display}"
            urgency = "low"
        else:
            message = f"{name} {current}: {display}"
            urgency = "critical" if current == "critical" else "normal"
        log_event(message)
        notify("S22 Workstation Monitor", message, urgency)
        if current == "critical":
            snapshot(f"automatic {message}", sample)
        states[name] = current
    save_runtime(runtime)


def snapshot(label: str, sample: Sample | None = None) -> None:
    sample = sample or collect_sample()
    with SNAPSHOTS_FILE.open("a") as fh:
        fh.write(f"\n===== {now()} — {label} =====\n\n")
        fh.write(f"Monitor version : {VERSION}\n")
        fh.write(f"Hostname        : {run_text(['hostname']) or 'unknown'}\n")
        fh.write(f"Kernel          : {run_text(['uname', '-a']) or 'unknown'}\n")
        fh.write(f"Uptime          : {sample.uptime_text}\n")
        fh.write(f"CPU utilization : {sample.cpu_utilization_pct:.1f}%\n")
        fh.write(f"Memory available: {sample.mem_available_kb / 1024:.1f} MiB\n")
        fh.write(f"Swap used       : {sample.swap_used_kb / 1024:.1f} MiB\n")
        fh.write(f"Swap in pages   : {sample.swap_in_pages}\n")
        fh.write(f"Swap out pages  : {sample.swap_out_pages}\n")
        fh.write(f"I/O PSI some/10 : {sample.io_pressure_some_avg10:.2f}%\n")
        fh.write(f"I/O PSI full/10 : {sample.io_pressure_full_avg10:.2f}%\n")
        fh.write(f"Storage used    : {sample.storage_used_pct:.1f}% ({sample.storage_free_bytes / (1024**3):.1f} GiB free)\n")
        fh.write(f"Chromium I/O    : read {sample.chromium_read_bytes} B, write {sample.chromium_write_bytes} B\n")
        fh.write(f"Thunderbird I/O : read {sample.thunderbird_read_bytes} B, write {sample.thunderbird_write_bytes} B\n")
        fh.write(f"CPU max         : {temp_text(sample.cpu_max_millic)}\n")
        fh.write(f"GPU             : {temp_text(sample.gpu_millic)}\n")
        fh.write(f"Battery         : {temp_text(sample.battery_millic)}\n")
        fh.write(f"USB             : {temp_text(sample.usb_millic)}\n\n")
        fh.write("--- Highest RSS processes ---\n")
        fh.write(run_text(["ps", "-A", "-o", "pid=,ppid=,%cpu=,rss=,etimes=,comm=,args=", "--sort=-rss"]) + "\n")


def pid_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError as exc:
        return exc.errno == errno.EPERM


def process_is_monitor_run(pid: int) -> bool:
    try:
        args = [part.decode(errors="replace") for part in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if part]
    except OSError:
        return False
    if "run" not in args:
        return False
    return any(
        arg == "workstation-monitor"
        or arg.endswith("/workstation-monitor")
        or arg == "workstation_monitor"
        or arg.endswith("/workstation_monitor")
        for arg in args
    )


def read_pid() -> int | None:
    try:
        pid = int(PID_FILE.read_text().strip())
    except (OSError, ValueError):
        PID_FILE.unlink(missing_ok=True)
        return None
    if pid_running(pid) and process_is_monitor_run(pid):
        return pid
    PID_FILE.unlink(missing_ok=True)
    return None


def write_pid(pid: int) -> None:
    tmp = PID_FILE.with_suffix(".tmp")
    tmp.write_text(f"{pid}\n")
    tmp.replace(PID_FILE)


def remove_pid_if_owned(pid: int) -> None:
    try:
        current = int(PID_FILE.read_text().strip())
    except (OSError, ValueError):
        return
    if current == pid:
        PID_FILE.unlink(missing_ok=True)


class MonitorLock:
    def __enter__(self) -> "MonitorLock":
        ensure_layout()
        self._fh = LOCK_FILE.open("a")
        fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, exc_type: Any, exc: BaseException | None, tb: Any) -> None:
        fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        self._fh.close()


def daemon_loop(start_message: str = "") -> None:
    config = load_config()
    interval = int(os.getenv("MONITOR_INTERVAL", config["monitor"]["interval_seconds"]))
    running = True
    def stop_handler(signum: int, frame: Any) -> None:
        nonlocal running
        running = False
    signal.signal(signal.SIGTERM, stop_handler)
    signal.signal(signal.SIGINT, stop_handler)
    try:
        while running:
            started = time.monotonic()
            try:
                sample = collect_sample()
                append_sample(sample)
                check_alerts(sample, config)
            except Exception as exc:
                log_error(f"sample failed: {exc}")
            delay = max(0.1, interval - (time.monotonic() - started))
            end = time.monotonic() + delay
            while running and time.monotonic() < end:
                time.sleep(min(1, end - time.monotonic()))
    finally:
        remove_pid_if_owned(os.getpid())


def spawn_monitor(message: str) -> int:
    ensure_layout()
    with OUT_FILE.open("a") as out, ERR_FILE.open("a") as err:
        proc = subprocess.Popen([sys.executable, "-m", "workstation_monitor", "run", message], stdout=out, stderr=err,
                                start_new_session=True, close_fds=True)
    write_pid(proc.pid)
    return proc.pid


def parse_start_args(args: list[str]) -> tuple[str, bool]:
    silent = False
    message_parts = []
    for arg in args:
        if arg == "--silent":
            silent = True
        else:
            message_parts.append(arg)
    return " ".join(message_parts).strip(), silent


def start_monitor(message: str, *, silent: bool = False) -> None:
    with MonitorLock():
        pid = read_pid()
        if pid is not None:
            if not silent:
                print(f"Monitor already running as PID {pid}")
            return
        pid = spawn_monitor(message)
        log_event("monitor start" + (f": {message}" if message else ""))
    print(f"Monitor started as PID {pid}")
    print(f"Version: {VERSION}")
    print(f"Metrics: {CSV_FILE}")


def stop_pid(pid: int) -> bool:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        remove_pid_if_owned(pid)
        return False
    for _ in range(30):
        if not pid_running(pid):
            break
        time.sleep(0.1)
    if pid_running(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    remove_pid_if_owned(pid)
    return True


def stop_monitor(message: str = "", quiet: bool = False) -> int | None:
    pid = read_pid()
    if pid is None:
        if not quiet: print("Monitor is not running")
        return None
    stopped = stop_pid(pid)
    if stopped:
        log_event("monitor stop" + (f": {message}" if message else ""))
        if not quiet: print("Monitor stopped")
        return pid
    if not quiet: print("Monitor is not running")
    return None


def restart_monitor(message: str) -> None:
    with MonitorLock():
        previous_pid = read_pid()
        if previous_pid is not None:
            stop_pid(previous_pid)
        new_pid = spawn_monitor(message)
        detail = f": {message}" if message else ""
        if previous_pid is None:
            log_event(f"monitor restart{detail}")
        else:
            log_event(f"monitor restart from PID {previous_pid} to PID {new_pid}{detail}")
    if previous_pid is None:
        print(f"Monitor restarted; previous PID: none; new PID: {new_pid}")
    else:
        print(f"Monitor restarted; previous PID: {previous_pid}; new PID: {new_pid}")
    print(f"Version: {VERSION}")
    print(f"Metrics: {CSV_FILE}")


def report() -> None:
    ensure_csv_header()
    with CSV_FILE.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    print("========================================")
    print("S22 Workstation Monitor Report")
    print("========================================\n")
    print(f"Monitor version : {VERSION}")
    print(f"Samples         : {len(rows)}")
    print(f"Metrics         : {CSV_FILE}\n")
    if not rows:
        print("No samples have been collected.")
        return
    def peak(name: str, fn=max) -> float:
        vals = [float(r[name] or 0) for r in rows]
        return fn(vals)
    print(f"Peak CPU utilization     : {peak('cpu_utilization_pct'):.1f}%")
    print(f"Lowest available memory  : {peak('mem_available_kb', min)/1024:.1f} MiB")
    print(f"Peak swap used           : {peak('swap_used_kb')/1024:.1f} MiB")
    print(f"Peak I/O pressure some/10: {peak('io_pressure_some_avg10'):.2f}%")
    print(f"Peak I/O pressure full/10: {peak('io_pressure_full_avg10'):.2f}%")
    print(f"Highest storage use      : {peak('storage_used_pct'):.1f}%")
    print(f"Final swap-in pages      : {float(rows[-1]['swap_in_pages'] or 0):.0f}")
    print(f"Final swap-out pages     : {float(rows[-1]['swap_out_pages'] or 0):.0f}")
    print(f"Peak Chromium read bytes : {peak('chromium_read_bytes'):.0f}")
    print(f"Peak Chromium write bytes: {peak('chromium_write_bytes'):.0f}")
    print(f"Peak Chromium RSS        : {peak('chromium_rss_kb')/1024:.1f} MiB")
    print(f"Peak Thunderbird RSS     : {peak('thunderbird_rss_kb')/1024:.1f} MiB")
    print(f"Peak CPU temperature     : {peak('cpu_max_millic')/1000:.1f}°C")
    print(f"Peak GPU temperature     : {peak('gpu_millic')/1000:.1f}°C")
    print(f"Peak battery temperature : {peak('battery_millic')/1000:.1f}°C")
    print(f"Peak USB temperature     : {peak('usb_millic')/1000:.1f}°C")


def notification_command(args: list[str]) -> int:
    action = args[0] if args else "status"
    runtime = load_runtime()
    if action in {"true", "false"}:
        runtime["notifications"] = action == "true"
        save_runtime(runtime)
        print(f"Notifications: {'enabled' if runtime['notifications'] else 'disabled'}")
    elif action == "status":
        print(f"Notifications: {'enabled' if runtime.get('notifications', True) else 'disabled'}")
    elif action == "test":
        message = " ".join(args[1:]) or "this is a test"
        if not runtime.get("notifications", True):
            print("Notifications are disabled")
            return 1
        notify("S22 Workstation Monitor", message)
        print(f"Notification sent: {message}")
    else:
        print("Usage: workstation-monitor notification true|false|status|test [message]", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="workstation-monitor",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Lightweight Termux workstation health monitor.",
        epilog=dedent(HELP_TEXT),
    )
    parser.add_argument("command", nargs="?", default="status", help="command to run, defaults to status")
    parser.add_argument("rest", nargs=argparse.REMAINDER, metavar="ARGS", help="command arguments")
    ns = parser.parse_args(argv)
    ensure_layout()
    message = " ".join(ns.rest).strip()
    match ns.command:
        case "start":
            start_message, silent = parse_start_args(ns.rest)
            start_monitor(start_message, silent=silent)
        case "run": daemon_loop(message)
        case "stop": stop_monitor(message)
        case "restart":
            restart_monitor(message)
        case "status":
            pid = read_pid()
            print(f"Monitor running as PID {pid}" if pid else "Monitor is not running")
            print(f"Version: {VERSION}")
            print(f"Notifications: {'enabled' if load_runtime().get('notifications', True) else 'disabled'}")
            if CSV_FILE.exists():
                lines = CSV_FILE.read_text().splitlines()
                for line in lines[-2:]: print(line)
        case "sample":
            sample = collect_sample(); append_sample(sample); check_alerts(sample, load_config())
            print(json.dumps(asdict(sample), indent=2))
        case "mark" | "event":
            label = message or "desktop slow"; log_event(label); sample = collect_sample(); append_sample(sample); snapshot(label, sample)
            print(f"Marked event: {label}")
        case "snapshot" | "dump":
            label = message or "manual"; snapshot(label); print(f"Snapshot written to {SNAPSHOTS_FILE}")
        case "report": report()
        case "notification" | "notifications": return notification_command(ns.rest)
        case "help":
            parser.print_help()
        case "config":
            action = ns.rest[0] if ns.rest else "show"
            if action == "show": print(CONFIG_FILE.read_text(), end="")
            elif action == "path": print(CONFIG_FILE)
            elif action == "edit": os.execvp(os.getenv("EDITOR", "vi"), [os.getenv("EDITOR", "vi"), str(CONFIG_FILE)])
            elif action == "reset": CONFIG_FILE.write_text(DEFAULT_CONFIG); print(f"Reset {CONFIG_FILE}")
            else: return 2
        case _:
            parser.print_help(); return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
