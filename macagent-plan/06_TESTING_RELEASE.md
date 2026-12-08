# Milestone 6 — evaluation, distribution and release

## Objective
Deliver a reproducible open-source MVP with measurable reliability and a documented threat model.

## Tasks
- Build offline eval suite with fake providers and recorded sanitized fixtures. Include at least 30 representative tasks spanning diagnostics, discovery, organization, refusal, ambiguity and failures. Add optional live-model evals with explicit budget and data controls.
- Measure task success, factual grounding, unauthorized execution rate, approval correctness, latency, tool count and provider cost. Separate model quality from executor reliability. Target zero unauthorized mutations in test suite; do not interpret this as proof of security.
- Test macOS versions/architectures available to maintainers; document actual coverage. Add CI lint, type checks, unit tests and safe integration tests. Pin dependencies and review supply chain.
- Write README, quickstart, architecture, threat model, privacy policy, permission matrix, undo limitations, troubleshooting and contribution guide. Include examples with fake output clearly labeled.
- Package with pyproject entry point; test wheel installation in clean environment. Create Homebrew tap formula with versioned release URL and verified checksum. No automatic model downloads or API key setup.
- Release tagged v0.1.0 with changelog and known limitations. Choose license with owner approval (MIT or Apache-2.0 candidates). Do not publish remotely without explicit user authorization.

## Acceptance
- Clean install and uninstall verified; uninstall documents separately retained user data.
- Demo: local-only diagnosis, file search, preview and approve a test-file move, undo, audit history, provider failure and denied unsafe request.
- All critical security regression tests pass. No known critical unresolved vulnerability at release; document remaining risks.
- Report actual benchmark results, not fabricated numbers.

## Post-MVP backlog
Native Swift helper where Python APIs are insufficient; MLX inference adapter; optional menu bar UI; user-opt-in scheduled diagnostics via launchd with explicit permission and stop controls; richer recovery; signed distribution; broader MCP integrations. Prioritize based on actual usage, not feature count.
