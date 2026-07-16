from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path

from .models import Sample


def run_text(args: list[str], *, timeout: int = 10) -> str:
    try:
        return subprocess.run(args, text=True, capture_output=True, timeout=timeout, check=False).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def read_key_values(path: Path) -> dict[str, int]:
    values: dict[str, int] = {}
    try:
        for line in path.read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2:
                try:
                    values[parts[0].rstrip(":")] = int(parts[1])
                except ValueError:
                    continue
    except OSError:
        pass
    return values


def read_meminfo() -> dict[str, int]:
    values = read_key_values(Path("/proc/meminfo"))
    values["SwapUsed"] = max(0, values.get("SwapTotal", 0) - values.get("SwapFree", 0))
    return values


def read_vmstat() -> dict[str, int]:
    return read_key_values(Path("/proc/vmstat"))


def read_cpu_times() -> tuple[int, int]:
    try:
        parts = Path("/proc/stat").read_text().splitlines()[0].split()[1:]
        nums = [int(x) for x in parts]
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        return sum(nums), idle
    except (OSError, ValueError, IndexError):
        return 0, 0


def cpu_utilization(interval: float = 0.25) -> float:
    total1, idle1 = read_cpu_times()
    time.sleep(interval)
    total2, idle2 = read_cpu_times()
    delta_total = total2 - total1
    if delta_total <= 0:
        return 0.0
    return max(0.0, min(100.0, 100.0 * (delta_total - (idle2 - idle1)) / delta_total))


def thermal_zones() -> dict[str, list[int]]:
    result: dict[str, list[int]] = {}
    for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            name = (zone / "type").read_text().strip()
            value = int((zone / "temp").read_text().strip())
        except (OSError, ValueError):
            continue
        if value > 0:
            result.setdefault(name, []).append(value)
    return result


def pressure_io() -> dict[str, float | int]:
    result: dict[str, float | int] = {
        "some_avg10": 0.0, "some_avg60": 0.0, "some_avg300": 0.0, "some_total": 0,
        "full_avg10": 0.0, "full_avg60": 0.0, "full_avg300": 0.0, "full_total": 0,
    }
    try:
        lines = Path("/proc/pressure/io").read_text().splitlines()
    except OSError:
        return result
    for line in lines:
        parts = line.split()
        if not parts:
            continue
        prefix = parts[0]
        for item in parts[1:]:
            key, value = item.split("=", 1)
            result[f"{prefix}_{key}"] = int(value) if key == "total" else float(value)
    return result


def process_rows() -> list[tuple[int, str, float, int, str]]:
    output = run_text(["ps", "-A", "-o", "pid=,comm=,%cpu=,rss=,args="])
    rows = []
    for line in output.splitlines():
        parts = line.strip().split(None, 4)
        if len(parts) != 5:
            continue
        try:
            rows.append((int(parts[0]), parts[1], float(parts[2]), int(parts[3]), parts[4]))
        except ValueError:
            continue
    return rows


def selected_rows(rows: list[tuple[int, str, float, int, str]], pattern: str) -> list[tuple[int, str, float, int, str]]:
    regex = re.compile(pattern)
    return [row for row in rows if regex.search(row[4]) or regex.search(row[1])]


def proc_stats(rows: list[tuple[int, str, float, int, str]], pattern: str) -> tuple[int, int, float]:
    selected = selected_rows(rows, pattern)
    return len(selected), sum(row[3] for row in selected), sum(row[2] for row in selected)


def fd_count(rows: list[tuple[int, str, float, int, str]], comm_pattern: str) -> int:
    regex = re.compile(comm_pattern)
    total = 0
    for pid, comm, *_ in rows:
        if not regex.search(comm):
            continue
        try:
            total += sum(1 for _ in Path(f"/proc/{pid}/fd").iterdir())
        except OSError:
            pass
    return total


def process_io(rows: list[tuple[int, str, float, int, str]], pattern: str) -> tuple[int, int]:
    read_bytes = 0
    write_bytes = 0
    for pid, *_ in selected_rows(rows, pattern):
        values = read_key_values(Path(f"/proc/{pid}/io"))
        read_bytes += values.get("read_bytes", 0)
        write_bytes += values.get("write_bytes", 0)
    return read_bytes, write_bytes


def collect_sample(version: str, storage_path: Path) -> Sample:
    mem = read_meminfo()
    vmstat = read_vmstat()
    psi = pressure_io()
    zones = thermal_zones()
    rows = process_rows()
    chromium_pattern = r"/chromium/chrome|--type=(renderer|zygote|gpu-process|utility)|^chromium"
    thunderbird_pattern = r"^thunderbird"
    x11_pattern = r"^termux-x11$|^com\.termux\.x11$"
    xfce_pattern = r"^xfce4-session$|^xfwm4$|^xfdesktop$|^xfce4-panel$"
    dbus_pattern = r"^dbus-daemon$"
    ssh_pattern = r"^ssh$|^sshd$"
    chromium = proc_stats(rows, chromium_pattern)
    thunderbird = proc_stats(rows, thunderbird_pattern)
    x11 = proc_stats(rows, x11_pattern)
    xfce = proc_stats(rows, xfce_pattern)
    dbus = proc_stats(rows, dbus_pattern)
    ssh = proc_stats(rows, ssh_pattern)
    chromium_args = [r[4] for r in rows if r[1].startswith("chromium")]
    count_type = lambda token: sum(token in arg for arg in chromium_args)
    cpu_values = [v for name, vals in zones.items() if name.startswith(("cpu-", "cpuss-")) for v in vals]
    usage = shutil.disk_usage(storage_path)
    used_pct = (usage.used / usage.total * 100.0) if usage.total else 0.0
    chromium_io = process_io(rows, chromium_pattern)
    thunderbird_io = process_io(rows, thunderbird_pattern)
    x11_io = process_io(rows, x11_pattern)
    xfce_io = process_io(rows, xfce_pattern)
    from datetime import datetime
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    return Sample(
        timestamp, version, run_text(["uptime"]), round(cpu_utilization(), 1),
        mem.get("MemTotal", 0), mem.get("MemFree", 0), mem.get("MemAvailable", 0),
        mem.get("Buffers", 0), mem.get("Cached", 0), mem.get("SwapTotal", 0), mem.get("SwapUsed", 0),
        vmstat.get("pswpin", 0), vmstat.get("pswpout", 0),
        float(psi["some_avg10"]), float(psi["some_avg60"]), float(psi["some_avg300"]), int(psi["some_total"]),
        float(psi["full_avg10"]), float(psi["full_avg60"]), float(psi["full_avg300"]), int(psi["full_total"]),
        usage.total, usage.used, usage.free, round(used_pct, 1),
        *chromium, fd_count(rows, r"^(chrome|chromium|exe)$"), *chromium_io,
        count_type("--type=renderer"), count_type("--type=gpu-process"), count_type("--type=utility"), count_type("--type=zygote"),
        *thunderbird, fd_count(rows, r"^thunderbird$"), *thunderbird_io,
        *x11, *x11_io,
        *xfce, *xfce_io,
        *dbus, *ssh,
        max(cpu_values, default=0), max(zones.get("gpuss-0", [0])),
        max(zones.get("battery", [0])), max(zones.get("usb-therm", [0])),
    )
