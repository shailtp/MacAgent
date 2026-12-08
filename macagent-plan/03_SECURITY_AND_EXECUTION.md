# Milestone 3 — security, mutations and undo

## Objective
Allow narrowly scoped system changes without giving the model unrestricted shell access.

## Policy
Read-only tools are allowlisted and scoped; sensitive reads require separate consent. Reversible mutations require explicit per-action or exact-plan approval. High-risk or irreversible actions are denied by default. Never bypass TCC, SIP, Gatekeeper or sandbox restrictions. No sudo, credential access, arbitrary scripts, destructive disk operations or remote downloads executed as code in v1.

## Tasks
- Implement deterministic policy with typed risk classes, path scopes, argument validation, and fail-closed defaults. Approval binds to canonical action, arguments, target and expiry; changed plans require new approval.
- Resolve symlinks, reject traversal and unexpected target types, check ownership and allowed roots, and mitigate TOCTOU using descriptor-relative operations where practical. Revalidate immediately before mutation; document residual races.
- Add preview/diff, dry-run, approval UI and noninteractive denial. Never infer approval from model text or tool output.
- Implement first mutations: create folder, move/rename file without overwrite, move to Trash via native API, graceful termination of a verified user-owned process. Verify PID identity to mitigate reuse; deny protected processes. No permanent deletion.
- Journal preconditions, inverse operation, execution status and verification in SQLite. Use transactions and durable intent records; reconcile interrupted runs. Undo only if original destination/state is safe; never overwrite new user data. Process termination is not undoable; disclose before approval.
- Audit records contain redacted arguments, timestamps, risk, approval and result; restrict file permissions. Avoid storing file contents or credentials.

## Acceptance
- Adversarial tests: shell metacharacters, path traversal, symlink escape, approval replay, changed arguments, PID reuse, malicious tool output and unauthorized MCP calls.
- Dry-run causes no mutation. Denied operations never reach executor. Undo restores test files or reports conflict without overwriting.
- Crash/restart leaves auditable state; failed verification is reported as uncertain, not success.
- All mutation tests use temporary fixtures, never real personal files.
