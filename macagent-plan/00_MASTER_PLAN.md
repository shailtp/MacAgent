# MacAgent — master implementation plan

## Mission
Build a local-first, macOS-specialized natural-language system assistant that runs inside existing terminals (Ghostty, iTerm2, Terminal.app). It is system-centric, not a codebase assistant or terminal emulator. `macagent "why is my Mac slow?"` should inspect real evidence, explain findings and propose safe actions from any working directory.

## Product scope
- System diagnostics: CPU, memory pressure, swap, disk, battery, processes, ports, network, installed applications and Homebrew packages.
- File discovery via Spotlight and bounded filesystem scans; safe organization, duplicate detection and reversible moves.
- Native integrations: Finder, application launch, Shortcuts, AppleScript and macOS permission awareness.
- Multi-step planning, tool execution, verification, bounded error recovery and interactive follow-ups.
- Local models through Ollama; optional cloud providers with explicit data-sharing policy.
- Persistent, user-controlled preferences, saved workflows, audit history and supported undo.
- Zsh integration, accessible terminal UI and Homebrew installation.

## Non-goals for v1
No replacement terminal, GUI automation by default, root daemon, autonomous background changes, arbitrary shell execution by default, credential extraction, automatic permission escalation, or claim of universal rollback. No Windows/Linux support initially.

## Architecture
Python 3.12+, Typer, Rich, Pydantic, SQLite, pytest; use uv for dependency management. Start with a custom bounded tool-calling loop; consider LangGraph only if durable branching/resumption warrants it. Native APIs through subprocess argument arrays and optional PyObjC. No shell=True. Keep provider SDKs behind adapters. Optional MCP integration after core policy enforcement works.

```text
CLI / Zsh -> session + orchestrator -> model adapter
                    |                     |
                    +---- typed tool proposals
                              |
                      policy + approval
                              |
                       native tool executor
                              |
                  verification + audit + undo journal
```

The model is an untrusted planner, never the authority for permissions. Tool output is untrusted data, not instructions. Policy decisions are deterministic and outside the model. Every execution route, including MCP and workflows, passes the same policy boundary.

## Suggested repository
```text
pyproject.toml
src/macagent/
  cli.py
  config.py
  agent/{loop,schemas,context}.py
  providers/{base,ollama,openai,anthropic}.py
  tools/{registry,system,files,apps,network,brew}.py
  security/{policy,approval,redaction,paths}.py
  execution/{runner,verification,journal}.py
  storage/{db,migrations}.py
  workflows/
  shell/
tests/{unit,integration,fixtures,evals}/
docs/
```

## CLI contract
`macagent ask "..."` (also allow `macagent "..."`), `macagent doctor`, `macagent plan "..."`, `macagent history`, `macagent undo RUN_ID`, `macagent config`, `macagent workflow list/run`, `macagent shell init zsh`. `--json`, `--dry-run`, `--local-only` and `--verbose` where applicable. Noninteractive mode denies mutations unless an explicitly scoped, validated authorization mechanism exists. Never silently enable it.

## Milestones and sequencing
1. Foundation and read-only diagnostics.
2. Agent loop and provider abstraction.
3. Security, controlled mutations and rollback.
4. Native macOS integrations.
5. Persistent context, workflows and shell UX.
6. Evaluation, packaging and release.

## Instructions to coding agent
Read this file and all milestone files before coding. Inspect the repository first; do not overwrite existing work. Implement one milestone at a time, in order. Before each milestone, list planned changes and assumptions. Prefer simple typed modules, dependency injection and small functions. Write tests alongside implementation; mock native commands and model responses. Do not execute destructive operations against the developer machine. Use temporary directories for mutation tests. Do not install global dependencies or request elevated privileges without explicit approval. At each milestone, report changed files, commands actually run, test results, known limitations and remaining tasks. Do not mark a milestone complete if acceptance criteria are unmet. Update a progress checklist in the repository. Ask before changing security policy or product scope.

## Global definition of done
All tests pass; lint/type checks pass; no secrets in logs; no unsupported capability claims; every mutation has policy checks, explicit approval, preconditions, verification and an audit record. Document unsupported macOS versions and permission failures. Target Apple Silicon and Intel where practical; verify on real macOS rather than claiming compatibility from mocks alone.

## Planning assumptions
Python-first CLI, bring-your-own-model, no paid service requirement, initial single-user local execution. These are proposed defaults, not user-confirmed requirements. Validate native API availability and provider versions during implementation.
