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
