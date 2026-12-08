# Milestone 5 — context, workflows and terminal experience

## Objective
Make MacAgent convenient for everyday use without introducing surveillance or hidden execution.

## Tasks
- SQLite schema and migrations for sessions, explicit preferences, tool runs, undo journal and named workflows. Restrict directory/file permissions; provide retention, export and delete controls.
- Persist only explicitly saved preferences and minimal audit metadata by default. Session history opt-in; no automatic filesystem indexing, shell history ingestion or continuous monitoring.
- Context retrieval by session and task; bound context size. Reinspect live system state rather than relying on stale cached metrics.
- Workflows use versioned declarative typed tool steps, validated parameters and risk declarations. Every step passes current policy; saved workflow is not blanket permission. Support preview and stop on failure.
- Zsh integration: optional function/alias and completion via `macagent shell init zsh`; print script for review, do not modify `.zshrc` automatically. Preserve exit codes, cwd and terminal behavior. Child process cannot change parent cwd; any future cd helper must be explicitly reviewed and safely quoted.
- Rich terminal UI with streaming observations, concise approval prompts, cancellation, no-color mode and machine-readable output. Do not use PTY unless a specific interactive tool requires it; avoid password prompts.
- Optional MCP adapters only for explicitly configured servers; external tools cannot bypass policy or data egress controls. Default off.

## Acceptance
- Works in Ghostty, iTerm2 and Terminal.app through ordinary CLI invocation (verify actual environments when available).
- Preferences can be inspected/deleted; retention applies; no secret values persisted.
- Saved workflow revalidates permissions and targets every run. Failure does not silently continue.
- Shell initialization is idempotent and does not change startup files without user action.
