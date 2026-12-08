# MacAgent

MacAgent is a local macOS diagnostics CLI. Milestone 1 provides two deterministic commands that work from a terminal with Python 3.12+ and uv available.

## Run from a checkout

Run these commands from the checkout to create the project environment and invoke each command.

```sh
uv sync
uv run macagent doctor
uv run macagent diagnose
uv run macagent diagnose --json
```

For use from another working directory, invoke the checkout's `.venv/bin/macagent` by its absolute path. An installed `macagent` on `PATH` can be invoked directly.

`doctor` checks macOS, native executables, access to diagnostic evidence, and whether Ollama is installed in a standard location. It makes no provider requests. `diagnose` reports a single snapshot of the system version, VM pages, physical memory, visible processes, the root filesystem, battery, visible TCP listeners, local network state, and standard Homebrew inventories.

Both commands report exit status `0` for success, `1` for a partial report, or `2` for an unsupported OS. With `--json`, the report includes typed error codes for unavailable checks and preserves evidence from successful checks.

## Scope and permissions

- The diagnostics run with the current user's access. Launch from a regular terminal account. If a probe is denied, the other checks continue and the report identifies the affected probe.
- Commands use fixed arguments and macOS executable paths. Network state comes from local OS queries. TCP listener inspection disables host and service name lookup. No external connectivity probe runs.
- Reports omit raw command stderr, command lines, and socket addresses. PID, port, interface, and package names can still describe your local setup.
- Homebrew inventory covers formula and cask directory names in `/opt/homebrew` and `/usr/local`. It does not launch `brew`, open package contents, or check for updates.
- A snapshot cannot establish the cause of a slowdown. VM page counts and per-process CPU samples are point-in-time observations.
- macOS is required. `arm64` and `x86_64` formats are covered by fixtures. See the [real-device smoke test](docs/milestone-1-smoke.md) for actual coverage and permission failures. Older macOS versions have no declared compatibility guarantee from this test run.

## Development checks

```sh
uv run ruff check .
uv run mypy
uv run pytest
```

See [PROGRESS.md](PROGRESS.md) for the Milestone 1 acceptance checklist.
