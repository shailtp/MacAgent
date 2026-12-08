# MacAgent progress

## Milestone 1 · Foundation and read-only diagnostics

**Status** · Implemented, acceptance verification pending. Milestones 2–6 have not started.

### Completed implementation

- [x] Read all seven specification documents in sequence and inspected the starting workspace.
- [x] Added the Python 3.12+ src-layout package, uv project metadata, and macOS CI workflow.
- [x] Added Typer/Rich `doctor` and `diagnose` commands with structured JSON reports and exit statuses.
- [x] Added typed tool contracts, a read-only allowlist, no-argument schemas, and typed errors.
- [x] Added a bounded subprocess runner with explicit working directory, minimal environment, and process-group cleanup on failure or cancellation.
- [x] Added system, VM, physical memory, CPU/process, disk, battery, TCP listener, local network, and Homebrew readers.
- [x] Added unit fixtures, CLI integration tests, usage documentation, and a separate real-device smoke record.

### Architectural decisions

- `src/macagent/tools/` owns native diagnostics and typed evidence. `execution/runner.py` owns native process lifecycle. `diagnostics.py` assembles reports and `cli.py` renders them.
- Native subprocesses use fixed absolute executable paths and argument vectors, `/` as their working directory, a C locale, closed stdin, capped stdout/stderr, and a time budget. Unknown tools and unexpected arguments fail before execution.
- `lsof` uses numeric TCP listener queries. `scutil` reads local network state. Homebrew inventory uses bounded directory reads from standard prefixes. `doctor` detects Ollama by file presence and exercises the native readers to report access limitations.
- Reports keep per-check errors and successful evidence together. Raw native stderr, process command lines, and socket addresses are omitted. Memory pages appear with the native page size and computed byte totals.
- The wheel uses setuptools. CI uses uv with a dependency group for pytest, Ruff, and mypy. No lockfile could be resolved in this environment.

### Acceptance verification

| Criterion | Result |
| --- | --- |
| Runs from arbitrary working directories | Native runner tests passed from a temporary directory. Report functions from the installed wheel ran outside the checkout. Console and module launch tests await Typer and project dependencies. |
| Clear missing-tool, permission, timeout, malformed-output, and unsupported-OS errors | Covered by passing runner, parser, and registry/report tests. Unsupported-OS CLI formatting and exit statuses await integration execution. |
| Apple Silicon, Intel, absent-battery and localized/unexpected fixtures | Passed. |
| Read-only by default, with no sudo or network calls | Fixed native argv, disabled listener name resolution, no inherited child credentials, local-only network-state read, and bounded filesystem inventory reviewed. The fixed-command test and runner isolation tests passed. |
| `uv run pytest`, Ruff and mypy pass | Pending. `uv run pytest`, `uv run ruff check .`, and `uv run mypy` could not start because uv is absent. PyPI DNS resolution failed in the execution sandbox. |
| Real-device smoke documented separately | Recorded for macOS 27.2.1 on Apple Silicon, including permission failures and the scope of the test. See [smoke results](docs/milestone-1-smoke.md). |

### Test results

- `PYTHONPATH=src /opt/anaconda3/bin/python -m pytest tests/unit -q` · **22 passed** with the locally available pytest 7.4.4 and Pydantic 2.5.3.
- `/opt/anaconda3/bin/python -m mypy --cache-dir /private/tmp/macagent-mypy src/macagent/tools src/macagent/execution src/macagent/diagnostics.py tests/unit` · **passed**, 10 files, mypy 1.10.0.
- Local `flake8`, `black --check`, and `isort --check-only` checks passed on `src` and `tests`. Ruff verification is pending.
- The full local pytest command stopped at CLI test collection because Typer is absent. The full local mypy command reported two missing Typer imports.
- Offline wheel build, installation into a temporary target, console entry-point metadata check, and native report smoke from a temporary directory passed. The wheel was installed without dependency resolution for this check.

### Known issues and pending tasks

- [ ] Provision uv and the declared dependencies, resolve the lockfile, and run all three required checks in a dependency-complete environment.
- [ ] Verify the installed CLI from an unrelated working directory. Run `doctor` and `diagnose` in a regular macOS terminal to verify the live process, physical-memory, and network-state successes. Native Intel and older macOS compatibility remain unverified.
- [ ] Obtain milestone review after acceptance verification. Keep Milestone 2 pending.
