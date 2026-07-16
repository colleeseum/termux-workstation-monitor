# Contributing

Termux Workstation Monitor is Termux-first and uses modern Python 3.11+.

## Environment

```bash
pkg install python git ruff perl
python -m pip install pytest
python -m pip install --user -e .
```

Do not install Ruff with `pip` on Termux. Use the native `pkg install ruff` package to avoid a local Rust/Cargo build.

## Checks

```bash
python -m compileall -q src
ruff check .
pytest
```

## Coding conventions

- Add type annotations to public functions and methods.
- Prefer typed private functions as well.
- Use `pathlib.Path` for paths.
- Use immutable `@dataclass(frozen=True, slots=True)` models where mutation is unnecessary.
- Avoid `Any` unless integration boundaries make it unavoidable.
- Keep collectors independent from persistence, alerting, and presentation.
- Missing Android metrics must degrade gracefully.

## Scope

The runtime application is Python. Perl is welcome in `tools/perl/` for regex-heavy log analysis, migration, and maintenance utilities.
