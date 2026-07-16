# Termux Workstation Monitor

> Build tools that make a phone feel like a workstation.

A lightweight Python health and diagnostics monitor for Android/Termux desktop workstations. It was developed on a Samsung Galaxy S22 Ultra running DeX, Termux:X11, XFCE, Chromium, Thunderbird, and native CLI workloads.

Version **1.0.0** records system, storage, process, memory, CPU, I/O-pressure, swap, and thermal metrics; creates diagnostic snapshots; tracks events; and sends XFCE notifications when configurable warning or critical thresholds are crossed.

## Features

- CPU utilization, available memory, swap usage, swap-in, and swap-out monitoring
- Process read/write-byte counters for Chromium, Thunderbird, Termux:X11, and XFCE
- Linux PSI system I/O pressure from `/proc/pressure/io`, when exposed by Android
- Storage total, used, free, and utilization percentage for the Termux home filesystem
- CPU, GPU, battery, and USB thermal monitoring from Android thermal zones
- Chromium, Thunderbird, Termux:X11, XFCE, D-Bus, and SSH process statistics
- Warning, critical, and recovered state transitions with hysteresis
- XFCE notifications through `notify-send`
- CSV metrics, event logs, detailed snapshots, and summary reports
- Runtime notification enable/disable without restarting the collector
- TOML configuration with no required third-party runtime dependencies

## Requirements

- Termux with Python 3.11 or newer
- Android `/proc` metrics and thermal zones under `/sys/class/thermal`
- Optional: `notify-send` and an active XFCE/D-Bus session for notifications

Install the runtime tools:

```bash
pkg install python git
```

For XFCE notifications, install the package that provides `notify-send` in your Termux/X11 environment.

## Installation

The monitor itself has no third-party runtime dependencies, and its own package build should be lightweight.

> **Phone installation warning:** Do not install Ruff with `pip` on Termux. Install the native Termux package with `pkg install ruff`. A `pip` installation may fall back to building Ruff locally with Rust, Cargo, and Maturin. On the reference S22 Ultra, that source build ran for a long time, saturated CPU, memory, and approximately 8 GiB of swap, and the Termux desktop session terminated before the wheel completed.

Before any unexpectedly long local wheel build:

- Stop unnecessary applications and background workloads.
- Avoid a heavy DeX or Termux:X11 session when practical.
- Disable fast charging if heat becomes an issue.
- Use active cooling, such as a small fan, to reduce thermal throttling.
- Ensure sufficient free storage is available for temporary build files.

### From a cloned repository

```bash
git clone https://github.com/YOUR-GITHUB-USER/termux-workstation-monitor.git
cd termux-workstation-monitor
python -m pip install --user .
```

For active development, install the native development tools first, then use an editable application install:

```bash
pkg install ruff perl
python -m pip install pytest
python -m pip install --user -e .
```

Ruff must come from Termux (`pkg install ruff`), not from `pip`. pytest is installed with `pip` because it is not available in the tested Termux repositories.

Confirm the command is available:

```bash
workstation-monitor --help
```

### Upgrade

```bash
git pull
python -m pip install --user --upgrade .
```

## Developer environment on Termux

Prefer native Termux packages for developer executables:

```bash
pkg install python git ruff perl
python -m pip install pytest
python -m pip install --user -e .
```

- Ruff is installed with `pkg install ruff`; do not install it through the project extras or `pip` on Termux.
- pytest is installed with `pip` because it is not currently available as a native Termux package in the tested repositories.
- Ruff and pytest are development tools only. Neither is required to run the monitor.
- Perl is optional and intended for regex-heavy maintenance and log-analysis utilities.

Run the checks:

```bash
python -m compileall -q src
ruff check .
pytest
```

## Usage

```bash
workstation-monitor start "system start"
workstation-monitor status
workstation-monitor stop "end of DeX session"
workstation-monitor restart "fan enabled"

workstation-monitor sample
workstation-monitor mark "desktop became slow"
workstation-monitor snapshot "before browser restart"
workstation-monitor report
```

### Notifications

Notification state is persistent and changes immediately without restarting:

```bash
workstation-monitor notification status
workstation-monitor notification false
workstation-monitor notification true
workstation-monitor notification test "this is a test"
```

### Configuration

The first command creates:

```text
~/.config/workstation-monitor/config.toml
```

```bash
workstation-monitor config show
workstation-monitor config path
workstation-monitor config edit
workstation-monitor config reset
```

The default editor is `vi`; set `EDITOR` to override it. A complete example is available at [`examples/config.toml`](examples/config.toml).

## Collected disk metrics

Process I/O counters are cumulative values read from `/proc/<pid>/io`. PSI values are read from `/proc/pressure/io`. Swap-in and swap-out counters are cumulative page counts from `/proc/vmstat`. Rates can be calculated from the difference between consecutive samples.

If Android does not expose a metric or denies access to a process file, the monitor records zero and continues rather than failing the complete sample.

## Data files

```text
~/logs/workstation-monitor/
├── metrics.csv
├── events.log
├── snapshots.log
├── runtime.json
├── monitor.pid
├── monitor.out
└── monitor.err
```

The monitor rotates `metrics.csv` automatically when its schema changes.

## Default thresholds

| Metric | Warning | Critical |
|---|---:|---:|
| CPU utilization | 85% | 95% |
| Available memory | 1024 MiB | 512 MiB |
| Swap used | 256 MiB | 512 MiB |
| CPU temperature | 80°C | 90°C |
| GPU temperature | 75°C | 85°C |
| Battery temperature | 42°C | 45°C |
| USB temperature | 45°C | 50°C |

Each threshold includes a configurable clear margin to prevent repeated alerting near a boundary.

## Design and roadmap

- [`DESIGN.md`](DESIGN.md) explains the language, configuration, typing, and component choices.
- [`docs/architecture.md`](docs/architecture.md) describes the collector-to-alert data flow.
- [`docs/metrics.md`](docs/metrics.md) documents the current metrics.
- [`ROADMAP.md`](ROADMAP.md) tracks Prometheus, Grafana, and later extensibility work.

## License

BSD 3-Clause License. See [`LICENSE`](LICENSE).

## Creating a release

The repository includes a tag-driven GitHub Actions release workflow. Before creating a tag, update the version in `pyproject.toml` and commit the change.

Create and push an annotated tag whose value matches the package version:

```bash
git tag -a v1.0.0 -m "Release 1.0.0"
git push origin v1.0.0
```

The workflow then:

1. verifies that the tag matches the version in `pyproject.toml`;
2. compiles the source and runs pytest;
3. builds a Python wheel and source distribution;
4. installs and smoke-tests the generated wheel;
5. creates a GitHub Release with generated release notes;
6. attaches the `.whl` and `.tar.gz` artifacts to the release.

A mismatched tag, such as `v1.0.1` while `pyproject.toml` still contains `1.0.0`, fails before publishing anything.
