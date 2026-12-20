# MacAgent

MacAgent is a local macOS assistant for evidence-based diagnostics, scoped file discovery, and explicitly approved automation. It runs in a terminal with Python 3.12+ and uv. Core diagnostics work without an inference server. Optional local and cloud models select read-only diagnostics.

[Quickstart](docs/quickstart.md) · [Architecture](docs/architecture.md) · [Security and permissions](docs/security.md) · [Privacy](docs/privacy.md) · [Troubleshooting](docs/troubleshooting.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)

## Run from a checkout

Run these commands from the checkout to create the project environment and invoke each command.

```sh
uv sync --locked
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

Run the 36-case offline evaluation with `uv run --locked python -m evals.run`. See [evaluation results](docs/evaluation.md) and [PROGRESS.md](PROGRESS.md) for acceptance records.

## Ask and plan

Milestone 2 adds a model that selects relevant read-only checks. MacAgent renders the answer from measured evidence and names the native source for each observation.

```sh
uv run macagent ask "Why is my Mac slow?" --local-only
uv run macagent "How much disk space is available?"
uv run macagent plan "Check memory and battery" --json
```

`plan` and `ask --dry-run` preview the diagnostic checks without executing them. Ctrl-C cancels an active run. Terminal progress goes to stderr. `--json` emits one report with status, evidence, unavailable checks, and provider-reported token usage. Agent exit statuses are `0` for a completed result or clarification, `1` for a partial or failed result, and `130` for cancellation.

### Provider configuration

Optional preferences go in `~/.config/macagent/config.toml`. The application reads this file when running `ask` or `plan`. It does not create or update the file.

```toml
provider = "ollama"
model = "qwen2.5:7b"
```

For Ollama, use a running local server at `127.0.0.1:11434`, with a supported model already installed. Set `OLLAMA_NO_CLOUD=1` in the environment that starts Ollama or set `disable_ollama_cloud` in Ollama's server configuration. MacAgent requires `/api/status` to report that cloud features are disabled before sending an inference request. See the [Ollama configuration instructions](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features).

To use OpenAI or Anthropic, set `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` in the environment and pass `--provider openai --allow-cloud` or `--provider anthropic --allow-cloud` on the individual command. `--local-only` blocks cloud adapters even when cloud permission is present. Model identifiers can be overridden with `--model`.

For every provider, MacAgent maps the question to supported diagnostic topics locally. Requests contain those topics, check statuses, the macOS version, and a coarse working-directory category. Raw questions, paths, file contents, native output, and numeric observations stay on the Mac. Provider credentials go only in authorization headers to the chosen provider. Providers choose among the tools in scope. An unsupported topic returns a clarification. Commands still run with the permissions of the current account, so some evidence may be unavailable.

## Approved changes and undo

Milestone 3 adds explicit `mutate`, `history`, and `undo` commands. Pick an **existing, private scope directory** beneath your macOS account home. Relative operands resolve inside the scope. `--dry-run` shows the proposed change without creating a journal or applying the operation.

```sh
uv run macagent mutate mkdir review --root "$HOME/Documents" --dry-run
uv run macagent mutate mkdir review --root "$HOME/Documents"
uv run macagent history --json
uv run macagent undo RUN_ID --dry-run
uv run macagent undo RUN_ID
```

Every change and undo requires a fresh, one-time approval in an interactive terminal. The preview shows the exact operation and target. Type the displayed `approve CODE` phrase within 60 seconds. A changed target requires a fresh preview.

- `mutate mkdir FOLDER --root ROOT` creates one folder. Undo requires the original folder to remain empty and unchanged.
- `mutate move FILE NEW_PATH --root ROOT` moves or renames a regular file. The destination's parent must already exist. The operation refuses an existing destination, including one created concurrently.
- `mutate trash FILE --root ROOT` moves a regular file through Foundation. Use `uv sync --extra trash` to enable it. The account must have an accessible, private, local `~/.Trash` directory. Undo can restore the verified Trash item if the original location is still free.
- `mutate terminate PID --root ROOT` sends `SIGTERM` only to a verified user-owned process whose executable is an eligible file inside the scope. System processes, privileged processes, and processes in the current terminal's group are denied. A process exit can be verified, but cannot be undone.

`history` lists the most recent 100 redacted records. SQLite stores approvals, execution results, and private inverse metadata in `~/.macagent/journal.sqlite3`. Verified moves record their inverse paths for undo. Those paths are private local metadata and are omitted from `history`. Failed or interrupted verification is shown as `uncertain`. Review actual state before retrying an uncertain operation.

The scope rejects symlinks, hard-linked source files, protected or hidden locations, non-user-owned targets, and mounted volumes. MacAgent rechecks identities before acting and opens file parents by directory descriptor. A same-account process can still race a file-name operation. Foundation's Trash call resolves an absolute path, and macOS `kill` uses a numeric PID. The tool revalidates immediately beforehand, but these interfaces leave a residual race. Mutations are macOS-only, and Trash availability also depends on local permissions.

## Native macOS tools

Milestone 4 adds explicit local commands for file discovery, optimization, and native app integration. File commands require an existing directory below the user's home. Paths and native evidence stay local.

```sh
uv run macagent find Screenshot --root "$HOME/Desktop" --json
uv run macagent duplicates --root "$HOME/Downloads"
uv run macagent organize --root "$HOME/Downloads"
uv run macagent port 11434
uv run macagent performance
uv run macagent network
uv run macagent brew
```

- `find` uses a literal filename query against Spotlight and a bounded directory scan. The result records index availability, skipped files, and search limits. Check folder-specific macOS access when a scope is inaccessible.
- `duplicates` groups by size, streams SHA-256, and rechecks identities. It reads only eligible local regular files in the explicit scope. It reports duplicates for review without deleting or moving anything.
- `organize` previews extension-based categories for up to 50 top-level files. It handles collisions by adding a numbered suffix. `--apply` reviews and approves each directory creation and atomic, journaled move individually. Use `history` and `undo` for eligible moves.
- `port` reports the process name and PID of visible TCP listeners for one port. `performance` combines CPU, VM, battery, and available pressure and swap observations. A snapshot alone cannot establish the cause of a slowdown or attribute battery drain to an app.

Desktop actions have the existing exact-action approval and audit gate. Use `--dry-run` for the preview.

```sh
uv run macagent reveal "Screenshot.png" --root "$HOME/Desktop" --dry-run
uv run macagent launch Calculator --dry-run
uv run macagent shortcuts list
uv run macagent shortcuts run SHORTCUT_ID --dry-run
```

Apps are selected from standard macOS application directories. Shortcuts are selected by their listed identifier and can perform independent side effects. Actual Finder selection may not be independently observable, and the journal reports uncertainty if verification is unavailable. These actions do not have automatic undo. Shortcut definition changes under an unchanged name and ID remain a native interface limitation.

Network and Homebrew checks contact external services only through the explicitly permitted options below. The HTTPS probe sends a HEAD request to Apple. Homebrew's metadata access may use its cache. The outdated check verifies that the existing portable Ruby runtime is present before invoking Homebrew and disables auto-update and analytics for the invocation.

```sh
uv run macagent network --probe --allow-network
uv run macagent brew --outdated --allow-network
```

The fallback scan caps traversal at 5,000 entries and eight nested levels, with a deadline and a 50-result limit. Duplicate hashing caps each file at 32 MiB and total input at 128 MiB. Hidden paths, symbolic links, other volumes, package interiors, and recognizable cloud-only or incompletely allocated files are excluded. Directory metadata and provider behavior can vary, so these checks are conservative and cannot guarantee that every synced file is locally available. No cloud download is explicitly requested. See the [Milestone 4 smoke test](docs/milestone-4-smoke.md) for tested native behavior and restrictions.

## Preferences, sessions, workflows, and Zsh

Milestone 5 adds a versioned local SQLite store at `~/.macagent/journal.sqlite3`. The existing audit and undo records migrate in place on the first authorized database write. `config list` shows saved database preferences. The legacy `~/.config/macagent/config.toml` remains a fallback. Explicit command-line provider and model choices take priority, followed by database preferences, then the TOML file. Changing or deleting a saved provider clears its associated saved model.

```sh
uv run macagent config set provider ollama
uv run macagent config set model llama3.2
uv run macagent config set retention_days 30
uv run macagent config list --json
uv run macagent config delete model
```

API keys remain environment-only. Session recording requires `--session NAME` on each `ask` or `plan` invocation. A session stores diagnostic topic names, run status, and tool statuses. Exact queries, answers, file contents, raw native output, metrics, and credentials stay out of session records. A supported follow-up such as `check again` reuses the previous diagnostic topics and collects fresh evidence.

```sh
uv run macagent ask "Check my disk space" --session laptop --local-only
uv run macagent ask "check again" --session laptop --local-only
uv run macagent session list
uv run macagent session show laptop --json
uv run macagent session delete laptop
```

Named workflows are versioned JSON definitions, imported explicitly from a local user-owned `.json` file. A workflow can contain registered diagnostics, scoped file searches and duplicate checks, port lookups, approved file/process actions, and desktop actions. Each step declares its risk, which is checked against current policy.

For example, save this JSON as `disk-workflow.json` in your project folder.

```json
{
  "version": 1,
  "steps": [
    {"kind": "diagnostic", "risk": "read_only", "tool": "disk"},
    {"kind": "diagnostic", "risk": "read_only", "tool": "memory"}
  ]
}
```

```sh
uv run macagent workflow save health disk-workflow.json
uv run macagent workflow show health
uv run macagent workflow run health --dry-run
uv run macagent workflow run health --json
uv run macagent workflow delete health
```

The preview displays ordered declarations without executing tools. The actual run verifies each current target, requires separate interactive approval for sensitive reads and mutations, and stops at the first failed or uncertain step. Saved definitions do not grant authority by themselves. Partial effects from previously approved steps remain in the undo journal. The following are additional step forms. Replace `/Users/example/Downloads` with an existing directory under your own account home.

```json
[
  {"kind":"find","risk":"sensitive_read","root":"/Users/example/Downloads","query":"Screenshot"},
  {"kind":"mutation","risk":"reversible","operation":"move","root":"/Users/example/Downloads","target":"photo.png","destination":"Images/photo.png"},
  {"kind":"port","risk":"read_only","port":11434}
]
```

A workflow has at most 20 steps. Use the corresponding `mkdir`, `trash`, `terminate`, and `reveal` mutation operation with its current risk. Desktop steps declare `{"kind":"desktop","risk":"high_risk","operation":"launch","target":"Calculator"}` or use `run_shortcut` with an exact shortcut identifier. Saved workflows use local diagnostic tools. External connectivity probes and Homebrew metadata requests remain explicit commands.

### Local data controls

The default retention window is 30 days for opted-in sessions and workflow run metadata. Expired records are omitted from active views and pruned on eligible writes or an explicit `data prune` command. Mutation audit and undo records are retained until explicitly pruned or cleared. `data prune --audit` requires confirmation and expires eligible old audit records while preserving uncertain or dependent records. Clearing audit records also removes the corresponding ability to undo them. It leaves the actual filesystem state intact.

```sh
uv run macagent data export --json
uv run macagent data export --include-recovery --json
uv run macagent data prune
uv run macagent data clear sessions
```

Export includes explicitly saved workflow definitions and may therefore contain user-supplied filenames and paths. `--include-recovery` adds private inverse metadata. Use `data clear preferences`, `data clear workflows`, or `data clear audit` to clear a category after interactive confirmation. SQLite storage remains private and local. No periodic collection or cleanup process runs.

### Zsh and terminal output

Print and review the optional Zsh integration with `uv run macagent shell init zsh`. To use it regularly, ensure the installed `macagent` executable is available on `PATH`, save the printed script to a file, then source it manually after Zsh completion initialization. It adds an optional `ma` function, preserves arguments, the current directory and exit status, and registers command completion when `compdef` is available. Re-sourcing the script is idempotent and leaves startup files untouched.

Use `NO_COLOR=1` or the global `--no-color` flag before a command for plain output. `--json` keeps structured output on stdout. Progress and interactive approval prompts go to stderr. Ctrl-C cancels an active agent or workflow run. MCP integration remains disabled.

```sh
uv run macagent --no-color doctor
uv run macagent shell init zsh
```
