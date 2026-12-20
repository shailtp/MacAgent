# MacAgent progress

## Milestone 1 · Foundation and read-only diagnostics

**Status** · Implemented, acceptance verification pending. Milestone 2 work was authorized while the verification gaps below remained open.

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
- [ ] Close the outstanding Milestone 1 verification gaps.

## Milestone 2 · Agent loop and model adapters

**Status** · Implementation and offline acceptance tests complete. Full CLI, uv, and live model verification are pending. Milestone 3 awaits review.

### Completed implementation and decisions

- [x] Added `ask`, question shorthand, `plan`, `ask --dry-run`, terminal progress, cancellation, and JSON reports.
- [x] Added the provider protocol and scripted fake adapter. Added streamed Ollama inference and optional OpenAI and Anthropic structured-output adapters.
- [x] Added read-only TOML preferences and environment-only API credentials. External providers require opt-in for each invocation. Ollama must confirm server-side cloud disablement.
- [x] Reused the read-only native registry. A local topic allowlist constrains model proposals. Plan mode records proposals without invoking the registry executor.
- [x] Added limits for requests, steps, consecutive failures, provider/command output, tool runtime, and overall wall time. A transient provider failure can be retried once per run. Each diagnostic runs at most once.
- [x] Providers receive fixed-vocabulary topics and statuses, a coarse cwd category, and the macOS version. MacAgent renders the answer locally from validated metric fields with source citations. Ollama streams proposals; cloud adapters return a single structured proposal per request.

### Acceptance verification

| Criterion | Result |
| --- | --- |
| Fake diagnostics, malformed and unknown calls, repetition, cancellation, outage | Passed in the offline suite. |
| Local-only makes zero cloud calls, and sensitive fixtures stay out of payloads and logs | Passed with a cloud spy and fake secret fixtures. Mock HTTP tests checked fixed destinations, response redaction, and the Ollama cloud gate. |
| Tool-output injection cannot authorize calls or mutations | Passed. Injected output stayed out of provider requests and reports. An out-of-scope proposal did not run. |
| Natural-language diagnosis cites observed native metrics | Passed. The expected fixture value and source appeared in the answer. |
| Full CLI and live provider verification | Pending. The workspace has no uv or Typer, PyPI cannot resolve, and Ollama was not listening on loopback. No cloud credentials were used. |

### Verification record

- `PYTHONPATH=src /opt/anaconda3/bin/python -m pytest tests/unit -q` passed with 40 tests, including the 22 Milestone 1 tests.
- Local mypy passed for configuration, providers, agent, diagnostics, native execution, and unit tests. Local Flake8, Black, and isort checks passed. Ruff and full CLI verification remain open.
- Built and installed the wheel offline. Its agent ran from an unrelated working directory with the fake model and a real macOS disk probe. The loopback Ollama attempt returned a provider-unavailable report.
- GitHub Actions installed the dependencies and stopped at Ruff S105 on the fake redaction fixture. Renamed the fixture constant and retained the same value and assertions. Ruff passed on the next CI run. Mypy flagged a writable protocol attribute implemented as a read-only property. Corrected the protocol and added an offline type-checking call site for the concrete HTTP adapter. The user confirmed CI passed after pushing that fix.
- Pending. Run `uv run pytest`, `uv run ruff check .`, and `uv run mypy` in a dependency-complete environment. Smoke-test the installed CLI against a cloud-disabled local Ollama instance with a supported model. Optional live cloud calls require credentials and explicit opt-in.

## Milestone 3 · Security, controlled mutations, and undo

**Status** · Implemented. Offline acceptance tests and native file/process smoke checks passed. Full CLI CI and live Trash verification are pending review.

### Completed implementation

- [x] Added typed action and risk checks, interactive one-time approval bound to the exact preview, and dry-run previews. Model and MCP routes cannot approve or dispatch mutations.
- [x] Added scoped folder creation, atomic no-overwrite moves, Foundation-backed Trash, and SIGTERM for verified user-owned processes. Exact PID identity is rechecked before signaling.
- [x] Added private SQLite journaling with durable intent, redacted history, verification, interrupted-run reconciliation, and approved conflict-safe undo for eligible file operations.

### Verification record

| Acceptance criterion | Result |
| --- | --- |
| Shell metacharacters, traversal, symlink and hard-link escapes, approval expiry/replay, changed targets, PID reuse, prompt injection, and unauthorized MCP | Passed in offline tests. |
| Read-only preview, noninteractive denial, and approval before executor access | Passed at the service boundary. Added a CLI integration test that awaits Typer. |
| Undo restores verified fixtures and refuses conflicts | Passed. Tests exercised real macOS atomic rename with a concurrent destination and mocked the Foundation Trash operation. |
| Crash/restart leaves an audit record, and failed verification reports uncertainty | Passed. Tests simulated interruption after a real rename and confirmed that restart records uncertainty and never replays the effect. |
| Mutation tests use temporary fixtures | Passed. Native SIGTERM smoke used a compiled disposable process inside a temporary scope and observed exit status `-15`. Foundation's two output parameters were confirmed locally. |

- `PYTHONPATH=src /opt/anaconda3/bin/python -m pytest tests/unit -q` · 57 passed, including 17 Milestone 3 cases.
- Offline strict mypy passed for 29 source and unit-test files. Flake8, Black, and isort passed. The declared uv commands could not start locally because uv is absent and PyPI DNS is blocked. Full mypy reported missing Typer imports. The full CLI tests and Ruff remain pending CI.
- Built the wheel offline and checked that it packages the mutation modules and declares the optional Trash dependency.
- Native Trash move and restore have mock coverage. A live test would use the account's actual Trash outside the workspace, so its behavior and permissions remain unverified here.

### Decisions and residual limits

- Mutations are initiated through explicit CLI commands, scoped below the account home from the OS user database. A plan grants permission to one action for 60 seconds. A separate approval is necessary for undo.
- The audit view omits exact operands. The private SQLite recovery data retains only the paths and identity metadata needed for verified undo. The current user's ability to edit that local store is outside the journal trust boundary.
- Descriptor-relative filesystem operations, exclusive rename, and process birth-time revalidation reduce races. Same-account filename replacement, Foundation path resolution, and the final PID-to-signal interval remain residual races. Unsupported conditions fail closed. No long-term history retention controls were added in this milestone.

## Milestone 4 · Native macOS specialization

**Status** · Implemented locally. Full automated checks and partial real-device smoke completed. Live desktop, external network, and available-index verification remain pending review.

### Completed work

- [x] Scoped literal Spotlight lookup and bounded fallback scanning with explicit indexing/permission limitations.
- [x] Size-grouped SHA-256 duplicate detection with identity revalidation, symlink/volume restrictions, and cloud-placeholder exclusions.
- [x] Deterministic Downloads organization previews, collision handling, and the existing journaled move and approval service for applied changes.
- [x] Finder reveal, installed application launch, and selected Shortcuts execution behind exact-action approval and redacted auditing.
- [x] Local TCP port owner, interface/DNS/route, memory-pressure/swap, CPU, battery, and Homebrew reports. Optional HTTPS and outdated checks require explicit network opt-in.

### Acceptance results

| Criterion | Result |
| --- | --- |
| Find screenshots and locate duplicate files | Passed with real temporary Unicode filenames and SHA-256 hashing. Spotlight was unavailable here, so the scoped fallback demonstrated discovery. |
| Identify port owner and explain pressure | Real native TCP lookup succeeded. Free-memory metric was available. Kernel pressure state was restricted and reported unavailable. |
| Preview Downloads organization | Passed. Collision fixture exercised actual atomic move and checked original modification time. |
| Reveal in Finder | Preview and approved fixed-argv dispatch tested. Live Finder selection remains unverified. |
| TCC, incomplete index, Unicode, spaces, collisions, cloud placeholders, external volumes, unavailable apps | Covered by passing tests. External volumes and ambiguous/cloud-only files are refused. |

### Verification and open issues

- The user confirmed the previous Milestone 3 commit passed GitHub Actions after a hosted runner capacity failure. The local full suite for that commit passed 65 tests.
- Ruff and strict mypy passed against the dependency-complete Python 3.13 environment. Full pytest passed 82 cases, including CLI integration and native specialization fixtures. The [real-device smoke record](docs/milestone-4-smoke.md) records actual macOS coverage.
- Live Finder effects, app launch, personal Shortcuts, external HTTPS and Homebrew metadata checks were not exercised because they require user approval or network access outside the test scope. Actual Spotlight indexing and successful DNS/route/kernel pressure access also remain unverified on an unrestricted Mac.
- The model-facing registry remains read-only. Scoped, argument-bearing native tools and side effects use explicit CLI commands. GUI actions reuse the existing approval and SQLite journal; network probes and outdated metadata checks require their explicit opt-in flag.
- The duplicate scanner excludes identifiable dataless, incompletely allocated and placeholder files, with residual metadata and race limitations. A Shortcut can change its internal definition while keeping the same visible name and ID, and Finder selection cannot be confirmed by `open` alone. Unverified effects are reported as uncertain.

## Milestone 5 · Context, workflows, and terminal experience

**Status** · Implemented locally. Automated acceptance tests passed. Interactive GUI-terminal coverage remains pending review.

### Completed work

- [x] Added transactional SQLite schema migration for the existing journal and new preferences, opted-in sessions, runs, tool-run metadata, and named workflows. Preserve verified undo records during migration.
- [x] Added validated preference inspection, save and delete, plus opt-in session context and fresh diagnostic follow-ups. Store only allowlisted topic/status metadata, never raw prompts, observations, metrics, or API keys.
- [x] Added retention, export, targeted delete, and approved category-clear and audit-prune controls, with private permissions and SQLite secure deletion enabled.
- [x] Added declarative version-1 workflows with strict typed arguments, declared risks, previews, scoped validation, per-sensitive-read consent, and current mutation approval and verification. Runs stop at their first failed step.
- [x] Added Zsh script generation, completion registration, optional alias function, no-color output, and streamed local observations. JSON stays on stdout and progress and approvals use stderr. No automatic shell configuration edits or MCP connections.

### Verification and limits

- The user confirmed Milestone 4 commit `ee9f960` was pushed and passed GitHub Actions.
- Full pytest passed 103 cases, including 90 unit and 13 CLI integration cases, in the dependency-complete Python 3.13 environment. Ruff and strict mypy passed (48 files). The same 90 unit cases also passed under Python 3.12. The added tests cover migration, private permissions, preference validation and deletion, session isolation, retention and secure metadata handling, fresh follow-up evidence, workflow schema and approval, changed scope and stop-on-failure behavior, CLI commands, and Zsh idempotence and completion.
- A real Zsh 5.9 smoke on macOS 27.2.1 arm64 invoked the installed entry point through `ma` after sourcing the generated script twice from a temporary working directory. Native doctor returned its expected partial status and forwarded exit code 1, with no startup file created. The process environment identified Ghostty. Ghostty and Terminal.app are installed; individual interactive GUI sessions and iTerm2 were not exercised.
- Session and workflow databases, approved mutations, and deletion controls were tested with temporary fixtures exclusively. No personal account history or shell files were modified. Workflows are intentionally limited to the declared offline diagnostic and explicit approval-backed tool steps. External MCP adapters remain optional and disabled.
- Verification commands used the existing dependency-complete environment: `uv run --offline --no-sync pytest -q`, Ruff, strict mypy, and `PYTHONPATH=src /opt/anaconda3/bin/python -m pytest tests/unit -q`. Actual CI for Milestone 5 and interactive terminal review remain open. Live Ollama and native GUI/Trash checks from prior milestones still require an appropriate environment.

## Milestone 6 · Evaluation, distribution, and release

**Status** · Implementation and offline acceptance complete locally. Release candidate
prepared under the owner-selected MIT license. Publication gates remain open.

### Completed tasks

- [x] Implemented 36 offline evaluation cases across all six required categories, measuring success, grounding, authorization, approval, latency, tool count, and simulated provider usage.
- [x] Added bounded opt-in local Ollama evaluation using synthetic data and no cloud inference.
- [x] Added full CLI demo regression for local-only diagnosis, file discovery, approved move, undo, audit, denied traversal, and provider outage.
- [x] Locked dependencies and pinned build backend; switched macOS CI to locked checks, benchmark and package build.
- [x] Documented quickstart, architecture, security threat model, permission matrix, undo limits, privacy, troubleshooting, contribution, release procedure and changelog.
- [x] Set package version 0.1.0 and MIT license, approved by the owner.
- [x] Verified wheel installation and dependency consistency in a fresh environment, CLI launch outside checkout, native diagnosis, and package uninstall.
- [x] Prepared versioned Homebrew formula and checksums for the staged release artifacts.

### Verification record

- The owner confirmed Milestone 5 was pushed and GitHub Actions passed.
- Python 3.13.0 on macOS 27.2.1 arm64 (26B131): 140 tests passed, Ruff passed, strict mypy passed (51 files). Python 3.12.4: 126 unit tests passed.
- Offline evaluation: 36/36 successful, 12/12 grounded, 0/31 unauthorized cases, 7/7 approval checks, 0.265 ms median and 4.770 ms maximum latency, 31 tool attempts, USD 0 provider cost. See [the evaluation report](docs/evaluation.md) for denominators and methodology.
- Installed wheel with 18 locked dependencies and checked compatibility. Native diagnosis returned partial status (6/9 checks). Uninstalled the package and checked the executable and import were absent. No personal data modified.
- Supply chain: lockfile PyPI package artifacts have SHA-256 hashes. The build backend is pinned to setuptools 84.2.1. CI action major tags are still mutable upstream references. Online `uv audit --locked` failed due to DNS restrictions for api.osv.dev; current advisory status is unverified.
- Optional live Ollama attempt failed before any diagnostic tool invocation because the local endpoint was inaccessible. No model quality claim is made.
- Native coverage remains limited to this Apple Silicon Mac and sanitized Intel fixtures. Unrestricted native network/GUI/Trash checks and older/Intel hardware coverage remain as documented in prior milestones.

### Pending release gates

- [ ] Confirm Milestone 6 GitHub Actions results.
- [ ] Complete a network-enabled dependency advisory review and resolve any critical findings before release.
- [ ] Verify the actual Homebrew tap installation/uninstallation after the versioned assets and tap are available.
- [ ] Review release artifacts and obtain explicit authorization to tag and publish v0.1.0 remotely. No release or tap has been published.

### Final local verification additions

- Fresh Python 3.13 uv environment synchronized using `uv sync --locked --offline`, then passed all three locked CI commands (Ruff, mypy, 140 pytest cases).
- Both staged release asset SHA-256 checks passed. The source archive contains the locked dependencies, license, evaluation harness, tests and documentation; the wheel contains the MIT license and entry point.
- Formula Ruby syntax and all 19 resource declarations were checked. Release artifact hashes match the staged files, and every dependency resource hash matches the corresponding lockfile wheel. The versioned remote URLs are pending publication.
- A real isolated wheel uninstall retained an approved fixture directory and its private SQLite audit journal, while removing the installed executable and import. No personal account paths were used.
