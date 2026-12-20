# Troubleshooting

| Symptom | Action |
| --- | --- |
| Doctor or diagnose returns partial status | Inspect JSON error codes. TCC and native visibility can restrict individual probes. |
| Ollama unavailable | Start a local server with cloud disabled, check `ollama list`, and specify an installed model. |
| Ollama cloud gate fails | Check `curl http://127.0.0.1:11434/api/status` for cloud.disabled true. Restart Ollama with the appropriate local configuration. |
| Model proposes invalid tools | Narrow the diagnostic question or use deterministic diagnose. |
| Search misses files | Review scope permissions, indexing status, scan bounds, and cloud-placeholder exclusions. |
| Mutation denied | Verify the scope is a local user-owned directory, operands are eligible, and approval is current. |
| Undo conflicts | Inspect actual files and the audit record. Preserve existing destination contents. |
| Trash unavailable | Install the optional trash extra and verify local Trash access. |
| JSON mixed with terminal progress | Redirect stderr separately. JSON is emitted on stdout. |
| Homebrew runner unavailable in CI | Rerun when the hosted macOS runner is available. |
| Installation fails | Verify Python and uv, run `uv sync --locked`, and inspect dependency resolution errors. |
