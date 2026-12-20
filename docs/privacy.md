# Privacy policy

MacAgent collects native evidence on demand and displays it locally. No background telemetry,
automatic cloud inference, model downloads, or scheduled collection are implemented.

Model requests contain supported topic names, mode, check statuses, coarse working-directory
category and macOS version. Raw queries, filenames, contents, native output and numeric evidence
stay local. Ollama is contacted at loopback and must report cloud disabled. Explicit OpenAI
or Anthropic runs send the bounded context to the chosen service, subject to its own policies.
API keys are read from environment variables and sent to the selected provider in authorization
headers. They are excluded from configuration and local records.

Optional network diagnostics contact Apple via a fixed HEAD request or invoke Homebrew metadata
checks when explicitly requested. These services can observe network metadata.

The private SQLite database retains preferences, named workflows, opted-in session metadata,
and audit/recovery information. Saved workflows can contain exact user-supplied paths.
Recovery records retain operands and identity metadata to support undo. Session records omit raw
queries and observations. Default session/workflow run retention is 30 days. Audit records remain
until explicitly pruned or cleared. The legacy TOML configuration remains local.

Use `data export`, `data prune` and `data clear` to manage records. Exports may contain private
paths, especially when recovery data is included. SQLite secure deletion is enabled; backups,
filesystem snapshots and copies are outside MacAgent's control. Uninstalling retains local data.
