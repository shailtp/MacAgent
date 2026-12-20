# Contributing

Read the architecture and security documents and the milestone specifications.
Use Python 3.12+ and uv on macOS.

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked mypy
uv run --locked pytest
uv run --locked python -m evals.run
uv build
```

Use synthetic native output, fake model providers, and disposable temporary files.
Avoid modifying personal files, real Trash, shell configuration, credentials or persistent
data in tests. Keep mutation policy deterministic, approvals exact, and native dispatch
bounded. Add regression coverage for changed security behavior. Document native platform
coverage and remaining limitations. Dependency changes require reviewing the lockfile and
running an advisory scan (`uv audit --locked`) before release.

The optional live benchmark uses synthetic diagnostics and local Ollama only. Make no
external requests from automated tests. Report real results and identify mock coverage.
