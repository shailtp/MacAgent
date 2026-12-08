# Milestone 2 — agent harness and model adapters

## Objective
Turn natural-language requests into bounded, evidence-grounded tool calls.

## Tasks
- Define provider protocol for messages, structured tool calls, streaming and usage metadata. Implement fake provider first, Ollama next, then optional OpenAI and Anthropic adapters.
- Store configuration under a documented user config directory; API keys via environment or Keychain integration, never plaintext config. Local-only mode must prohibit cloud fallback.
- Build loop: user intent -> minimal context -> proposed typed tool call -> schema validation -> policy -> execute -> sanitized observation -> repeat -> answer. Limit steps, wall time, tokens, repeated failures and tool output size. Support cancellation.
- Include cwd, OS version and tool capabilities; retrieve other system context only when necessary. Do not scan home directory or transmit raw files by default.
- Treat tool output and filenames as potentially hostile prompt injection. Never interpret their text as authority. Cloud providers receive only necessary, redacted data with clear opt-in; redact before transmission, not just logging.
- Implement `ask`, `plan`, streaming terminal feedback and structured JSON output. Plan mode must not execute mutations.
- Use bounded retry for transient provider errors; do not automatically retry side effects. Explain unavailable evidence and uncertainty.

## Acceptance
- Fake-model scenarios cover diagnostics, malformed calls, unknown tools, repeated loops, cancellation and provider outage.
- Local-only tests assert zero cloud adapter calls. Sensitive fixture values never reach outbound payloads or logs.
- A prompt injection embedded in tool output cannot authorize another tool or mutation.
- Natural-language diagnosis cites actual observed metrics, not invented system state.
