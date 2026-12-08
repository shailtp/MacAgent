# Milestone 1 — foundation and read-only tools

## Objective
Ship a usable deterministic CLI and safe native diagnostics before adding an LLM.

## Tasks
- Scaffold src-layout package, uv environment, Typer/Rich CLI, pytest, Ruff and mypy. Add CI for macOS.
- Define ToolSpec, ToolCall, ToolResult, RiskLevel, RunContext and typed error codes. Registry validates arguments and declares risk, output limits and timeouts.
- Implement runner with argv arrays, controlled environment, explicit cwd, timeout, bounded output, process cleanup and no shell interpolation. Never expose inherited secrets in logs.
- Add read-only tools: system version/architecture (`sw_vers`, `uname`), memory (`vm_stat`, `sysctl`), CPU/process snapshot (`ps`), disk (`df`), battery (`pmset -g batt`), listening ports (`lsof`), network status (`scutil`), Homebrew inventory if installed. Parse defensively and preserve units. Prefer native structured APIs where available.
- Add `doctor` for OS compatibility, dependencies, provider availability and permission diagnostics; no automatic installation.
- Build deterministic `diagnose` output with observations, evidence, limitations and suggested next steps. Avoid declaring causation from a single snapshot.

## Acceptance
- Runs from arbitrary cwd; no dependence on a project directory.
- Missing tools, denied permissions, timeout, malformed output and unsupported OS produce clear errors.
- Fixtures cover Apple Silicon/Intel differences, absent battery and localized/unexpected output.
- Read-only diagnostics never modify system configuration; no sudo or network calls by default.
- `uv run pytest`, lint and type checks pass. Document real-device smoke test results separately.
