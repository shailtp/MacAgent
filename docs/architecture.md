# Architecture

The CLI uses Typer and Rich. Pydantic validates tool proposals, registry calls, workflow
definitions and structured reports. HTTPX provides streaming provider adapters. SQLite
stores local state. The implementation is synchronous inside bounded native calls and
uses asyncio for the bounded provider loop.

```mermaid
flowchart TD
    A[CLI and Zsh] --> B[Agent loop]
    B --> C[Provider adapter]
    C --> B
    B --> D[Read-only typed registry]
    A --> E[Explicit native commands and workflows]
    E --> F[Deterministic policy and approval]
    F --> G[Native executor]
    D --> G
    G --> H[Evidence and verification]
    H --> I[Private audit and undo journal]
    A --> J[Opt-in sessions and preferences]
```

The model sees topic labels, check statuses, coarse context and macOS version. The
agent accepts only a typed tool selection and renders numeric evidence locally.
The registry checks the tool, argument schema, risk and platform before dispatch.
Native adapters use fixed argument vectors, bounded output and deadlines.

Explicit CLI mutations and declarative workflows use the same mutation service.
Previews bind normalized parameters and target identities to short-lived one-time
approval. The journal records durable intent before execution and tracks verification.
An interrupted or uncertain action is never automatically replayed.

Source modules live in `src/macagent/` under agent, providers, tools, security, execution,
storage, workflows and shell. The evaluation harness uses fixture-native runners and
temporary local files. The optional Foundation adapter is only needed for Trash.
