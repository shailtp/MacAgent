# Threat model and permission matrix

Assets include user files, processes, account privacy, credentials, and undo records.
Threats include compromised or mistaken model responses, hostile native output, malicious
workflow definitions, traversal and aliases, stale approval, concurrent filesystem changes,
PID reuse, provider outage, and dependency compromise.

| Capability | Authorization and scope |
| --- | --- |
| Doctor, diagnose, local port/network/performance/Homebrew inventory | Current account, fixed read-only native calls |
| Model diagnostic selection | Read-only registry and question-derived topic allowlist |
| Cloud model | Explicit per-run opt-in; local-only takes precedence |
| Find, duplicates, organization preview | Explicit local directory below account home |
| Sensitive workflow reads | Interactive approval per step |
| Mkdir, move, Trash | Explicit scoped previews and exact interactive approval |
| Terminate | Exact approved eligible user-owned PID and executable; SIGTERM |
| Reveal, launch, Shortcuts | Explicit selected target and interactive approval |
| External HTTPS probe, outdated Homebrew metadata | Explicit network flag |
| Undo | Fresh approval and verified inverse preconditions |
| Clear data or prune audit | Explicit interactive confirmation |
| MCP, arbitrary shell, root escalation | Disabled |

Tool output cannot grant authorization. Model and MCP origins cannot execute mutations.
The provider receives no raw query, paths or native values. Path checks reject protected
locations, symlinks, hardlinks, other volumes and non-owned targets. Descriptor-relative
operations and exclusive rename reduce races and prevent overwrites. Approval expires after
60 seconds and is consumed once. Noninteractive changes are denied. The private local
audit database uses restrictive permissions and omits operands from history views.

## Residual risks and undo

The current OS account, local model service, native executables and dependency distribution
are trust boundaries. A compromised same-account process can modify local data, race native
operations, or alter configuration. Native Trash and PID signaling have residual race windows.
TCC and Spotlight can return incomplete evidence. Cloud-placeholder detection is conservative.
A Shortcut can change definition under a stable identifier and execute independent effects.
The audit database is not a tamper-proof log.

Only verified supported file actions have undo. A created directory must remain empty and
unchanged. A move or Trash item must retain identity and the original path must be free.
Undo does not recover overwritten or subsequently changed contents, network effects, terminated
processes, app actions, Shortcuts, or uncertain executions. Pruning or clearing recovery
records can remove undo eligibility. Review actual state before retrying an uncertain action.

Use a regular account and narrow scopes. Report suspected vulnerabilities privately to the
repository maintainer with a synthetic reproduction and omit credentials and personal paths.
Offline regression results are a sample of tested behavior, with remaining release checks
documented in the progress record.
