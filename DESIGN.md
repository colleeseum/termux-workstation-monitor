# Design

## Purpose

Termux Workstation Monitor helps make an Android phone running Termux, Termux:X11, XFCE, and DeX behave like an observable workstation.

## Why Python

The original monitor grew from a small Bash collector into an application with configuration, typed samples, alert state, reports, snapshots, notifications, and future Prometheus support. Python provides clearer error handling, packaging, testing, and data modelling while remaining readily available in Termux.

## Principles

- Termux-first, with no required third-party runtime dependencies.
- Fully typed public functions and methods.
- Immutable, slot-based dataclasses for collected samples.
- `pathlib.Path` for filesystem operations.
- TOML for user configuration and JSON for mutable runtime state.
- Collectors return data; alerting, persistence, and reporting consume it.
- Missing Android kernel metrics degrade gracefully rather than aborting a sample.
- Native Termux packages are preferred over `pip` for developer tools when available.

## Data flow

```text
Android /proc and /sys
        |
        v
Collectors -> typed Sample -> CSV exporter
                         |-> threshold evaluator -> event log / notification
                         |-> snapshot / report
                         `-> Prometheus exporter (planned)
```

## Configuration and state

- `~/.config/workstation-monitor/config.toml` contains stable user configuration and thresholds.
- `~/logs/workstation-monitor/runtime.json` contains mutable state such as notification enablement and current alert states.

Keeping these separate permits runtime changes without rewriting user configuration or restarting the monitor.

## Language choices

The runtime application is Python. Perl may be used in `tools/perl/` for regex-heavy log analysis, migration, and maintenance utilities. Ruff is installed as a native Termux package, not as a Python dependency.
