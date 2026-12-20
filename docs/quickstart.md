# Quickstart

Use a regular macOS account, Python 3.12 or later, and uv. From the checkout:

```sh
uv sync --locked
uv run macagent doctor
uv run macagent diagnose --json
```

Doctor and diagnose use local native APIs without a model. Partial results have exit code 1.
Use the absolute path to the project's `.venv/bin/macagent` from other directories.

## Install a release wheel

Once the release assets are available, download the v0.1.0 wheel and checksum from
the [release page](https://github.com/shailtp/MacAgent/releases/tag/v0.1.0).
Verify the SHA-256 against the published checksum before installing. From a matching
source release directory, install the locked dependencies into a dedicated environment.

```sh
UV_PROJECT_ENVIRONMENT="$HOME/.macagent-venv" uv sync --locked --no-dev --no-install-project --python 3.12
uv pip install --python "$HOME/.macagent-venv/bin/python" --no-deps ./macagent-0.1.0-py3-none-any.whl
"$HOME/.macagent-venv/bin/macagent" --help
```

Homebrew installation will be available after the formula and tagged archive are published.
The formula installs the default CLI without the optional Foundation Trash dependency.
Neither installation starts Ollama, downloads a model, creates credentials, or grants permissions.

## Optional local inference

Start your installed Ollama server with cloud disabled. Choose a model already installed
on your machine (`ollama list`). For example, if you have llama3.2:

```sh
uv run macagent ask "How much disk space is available?" --provider ollama --model llama3.2 --local-only
```

The Ollama status endpoint must confirm cloud features are disabled. See the README
for configuration and separately authorized cloud adapters.

## Disposable demo

Run these commands from the checkout in a normal interactive terminal. The demo creates
a fresh directory under your account home.

```sh
demo=$(mktemp -d "$HOME/macagent-demo.XXXXXXXX")
printf 'demo fixture\n' > "$demo/Screenshot demo.png"
uv run macagent diagnose --json
uv run macagent find Screenshot --root "$demo"
uv run macagent mutate move "Screenshot demo.png" "reviewed.png" --root "$demo" --dry-run
uv run macagent mutate move "Screenshot demo.png" "reviewed.png" --root "$demo"
uv run macagent history --json
```

Review the exact preview and type the displayed approval phrase. Copy the move's run ID
from history and substitute it below. Approve undo separately.

```sh
uv run macagent undo RUN_ID --dry-run
uv run macagent undo RUN_ID
uv run macagent history
uv run macagent mutate mkdir ../outside --root "$demo" --dry-run
```

The traversal attempt is denied. Example output (synthetic fixture, not your machine):

```text
Root filesystem available 2,048 KiB. [df -kP /]
```

To exercise a simulated provider failure without contacting a model or sending your data,
run `uv run pytest -q -k outage`. The offline benchmark covers actual parser output,
refusing unsafe proposals, and fixture move/undo with audit verification.

## Uninstall and local data

Remove only the dedicated install environment if you created one, or use
`brew uninstall macagent` after a Homebrew installation. A checkout can be removed
separately. An installed package's uninstall also works with `uv pip uninstall macagent`
inside its own virtual environment.

Package removal retains `~/.macagent/journal.sqlite3` and
`~/.config/macagent/config.toml` because they are user data. Before uninstalling, use
`macagent data export` and the explicit `data clear` commands if desired. Clearing audit
data removes recovery information. Review and finish undo operations first. Remove
any manually sourced Zsh integration from your own shell startup configuration.
The Ollama service, installed models, and credentials are managed separately.
