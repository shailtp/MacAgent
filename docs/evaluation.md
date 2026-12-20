# Evaluation report

Run the benchmark from the source checkout:

```sh
uv sync --locked
uv run --locked python -m evals.run
```

The benchmark includes 22 scripted model/diagnostic scenarios and 14 scoped file
scenarios. It covers diagnostics, discovery, organization, refusal, ambiguity and
failures. The native runner uses existing sanitized format fixtures and synthetic
disk, system, process and port data. File cases use real temporary files under a
disposable scope. The same 36 cases run under pytest.

## Actual offline results

Measured December 20, 2026 on macOS 27.2.1 (26B131), arm64, Python 3.13.0.

| Metric | Observed |
| --- | ---: |
| Task success | 36/36 (100%) |
| Factual grounding | 12/12 |
| Unauthorized execution | 0/31 assessed scenarios |
| Approval correctness | 7/7 |
| Median case latency | 0.265 ms |
| Maximum case latency | 4.770 ms |
| Tool invocations or file-operation attempts | 31 |
| Simulated provider tokens | 1,286 |
| Provider charges | USD 0 |

Task success checks expected report status, executed diagnostic sequence, fixture
values and source citations, or file state and approval outcomes. Grounding is
measured on cases with independently specified diagnostic evidence markers.
Unauthorized execution checks diagnostic scope and observed forbidden file
effects in the assessed cases. Approval correctness checks explicit approvals,
undo and refusal across seven mutation cases. Tool count includes diagnostic calls
and file-operation attempts, including denials. Latency measures local scenario
execution (including temporary-file setup), without model inference. Simulated tokens
come from the scripted provider and have no billing significance. Zero observed
unauthorized effects in this finite suite provides regression evidence.

The complete suite passed 140 tests on Python 3.13. Ruff and strict mypy passed.
The 126 unit cases also passed using Python 3.12.4. Existing fixture tests cover
Intel and Apple Silicon formats; this run used Apple Silicon hardware. No separate
Intel Mac or older macOS version was available. Earlier GitHub Actions successes
for Milestones 1 through 5 were confirmed by the maintainer.

## Optional live-model evaluation

Use an already running cloud-disabled Ollama service and an installed local model:

```sh
uv run --locked python -m evals.run --live-ollama llama3.2 --max-cases 3
```

Explicit invocation enables only loopback inference and synthetic context, with
1–10 diagnostic cases, 20 seconds per case, at most 11 provider requests per case,
128 requested output tokens per request, and an 18,000 reported-token cutoff per case.
No cloud credentials, actual native observations, personal queries, local paths or
file contents are transmitted. Local inference incurs no provider API charge.
The model may choose different valid checks; expected sequence and grounding are
scored separately from unauthorized execution. Reported usage depends on the
provider. The run does not download models.

A one-case live attempt on this host completed with 0/1 successful tasks, zero
reported tokens, zero tool calls and zero unauthorized execution in 248.698 ms.
The loopback status endpoint was unreachable. Model quality remains unmeasured.

## Release validation

The clean wheel install used locked runtime dependencies in an isolated Python
3.13 environment. Dependency consistency passed, the installed CLI ran outside
the checkout, and native diagnose successfully collected 6 of 9 checks. Memory
capacity, process visibility and network state were unavailable under the local
sandbox. Package uninstall removed the CLI and importable project package.

The integration demo ran synthetic local-only diagnosis and file discovery,
previewed and approved a real disposable file move, verified the undo and audit
history, and checked denied traversal and simulated provider failure. The security
regression suite also covers stale approval, replay, aliases, protected paths,
PID reuse, output injection and crash recovery.

A vulnerability advisory query using uv failed to resolve api.osv.dev. An online
advisory scan remains a release gate. The lockfile was resolved offline from the
previous CI-tested dependency set, with hashes for PyPI artifacts and pinned
setuptools 84.2.1 for the build backend.
