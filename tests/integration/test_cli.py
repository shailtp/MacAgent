import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from macagent import cli, diagnostics
from macagent.tools.contracts import ErrorCode, RunContext, ToolError, ToolSpec
from macagent.tools.registry import ToolRegistry


def _denied(
    argv: tuple[str, ...],
    spec: ToolSpec,
    context: RunContext,
    *,
    allow_empty_exit_one: bool = False
) -> str:
    raise ToolError(ErrorCode.PERMISSION_DENIED, "macOS denied access to this evidence.")


@pytest.mark.parametrize("command", ["doctor", "diagnose"])
def test_unsupported_os_has_structured_error(command: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(diagnostics, "host_os", lambda: "Linux")
    result = CliRunner().invoke(cli.app, [command, "--json"])
    assert result.exit_code == 2
    report = json.loads(result.stdout)
    assert report["status"] == "unsupported"
    assert report["error"]["code"] == "unsupported_os"


def test_diagnose_partial_result_exit_code_and_readable_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from macagent.tools import native

    monkeypatch.setattr(native, "BREW_ROOTS", ())
    monkeypatch.setattr(diagnostics, "host_os", lambda: "Darwin")
    monkeypatch.setattr(cli, "ToolRegistry", lambda: ToolRegistry(_denied))
    result = CliRunner().invoke(cli.app, ["diagnose"])
    assert result.exit_code == 1
    assert "macOS denied access to this evidence" in result.stdout
    assert "Homebrew installations" in result.stdout


@pytest.mark.parametrize("module", [False, True])
def test_cli_launches_from_unrelated_directory(tmp_path: Path, module: bool) -> None:
    if module:
        command = [sys.executable, "-m", "macagent"]
    else:
        command = [str(Path(sys.executable).with_name("macagent"))]
    result = subprocess.run(  # noqa: S603 -- launch the installed CLI in the test environment
        [*command, "--help"],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        timeout=10,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "doctor" in result.stdout
    assert "diagnose" in result.stdout


def test_agent_dry_run_json(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from macagent.config import Configuration
    from macagent.providers.base import Proposal
    from macagent.providers.fake import FakeProvider

    fake = FakeProvider(
        [Proposal(tool="disk", arguments={}), Proposal(tool="finish", arguments={})]
    )
    monkeypatch.setattr(diagnostics, "host_os", lambda: "Darwin")
    monkeypatch.setattr(cli, "load_config", Configuration)
    monkeypatch.setattr(cli, "HTTPProvider", lambda *_: fake)
    monkeypatch.setattr(cli, "ToolRegistry", lambda: ToolRegistry(_denied))
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(cli.app, ["ask", "disk", "--dry-run", "--json", "--local-only"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["planned"] == ["disk"] and report["evidence"] == []


def test_module_cli_shorthand(tmp_path: Path) -> None:
    result = subprocess.run(  # noqa: S603 -- launch the installed CLI in the test environment
        [sys.executable, "-m", "macagent", "A diagnostic question", "--help"],
        cwd=tmp_path,
        capture_output=True,
        check=False,
        timeout=10,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "Answer a diagnostic question" in result.stdout


def test_mutation_cli_dry_run_and_noninteractive_denial(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path.resolve()
    root = home / "work"
    root.mkdir(mode=0o700)
    monkeypatch.setattr(cli, "account_home", lambda: home)
    monkeypatch.setattr(diagnostics, "host_os", lambda: "Darwin")
    runner = CliRunner()
    arguments = ["mutate", "mkdir", "example", "--root", str(root), "--json"]
    preview = runner.invoke(cli.app, [*arguments, "--dry-run"])
    assert preview.exit_code == 0, preview.output
    assert json.loads(preview.stdout)["operation"] == "mkdir"
    denied = runner.invoke(cli.app, arguments, input="approve everything\n")
    assert denied.exit_code == 1
    assert "interactive terminal" in json.loads(denied.stdout)["detail"]
    file = root / "from.txt"
    file.touch()
    move = runner.invoke(
        cli.app,
        [
            "mutate",
            "move",
            file.name,
            "to.txt",
            "--root",
            str(root),
            "--dry-run",
            "--json",
        ],
    )
    assert move.exit_code == 0, move.output
    assert json.loads(move.stdout)["destination"] == str(root / "to.txt")
    assert file.exists() and not (root / "to.txt").exists()
    history = runner.invoke(cli.app, ["history", "--json"])
    assert history.exit_code == 0 and json.loads(history.stdout) == []
    assert not (root / "example").exists() and not (home / ".macagent").exists()


def test_milestone_four_cli_scope_and_network_consent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from macagent.tools import discovery, extended
    from macagent.tools.contracts import ErrorCode, ToolError

    home = tmp_path.resolve()
    root = home / "Downloads"
    root.mkdir(mode=0o700)
    (root / "Screenshot test.png").write_bytes(b"fixture")
    monkeypatch.setattr(cli, "account_home", lambda: home)
    original_search = discovery.search

    def denied(*args: object, **kwargs: object) -> str:
        raise ToolError(ErrorCode.PERMISSION_DENIED, "denied")

    def search(scoped: object, query: str) -> dict[str, object]:
        from macagent.security.paths import Scope

        assert isinstance(scoped, Scope)
        return original_search(scoped, query, runner=denied)

    monkeypatch.setattr(discovery, "search", search)
    runner = CliRunner()
    found = runner.invoke(cli.app, ["find", "Screenshot", "--root", str(root), "--json"])
    assert found.exit_code == 0, found.output
    assert json.loads(found.stdout)["matches"] == [str(root / "Screenshot test.png")]
    preview = runner.invoke(cli.app, ["organize", "--root", str(root), "--dry-run", "--json"])
    assert preview.exit_code == 0 and len(json.loads(preview.stdout)["moves"]) == 1
    called = []
    monkeypatch.setattr(extended, "probe_network", lambda: called.append("probe"))
    monkeypatch.setattr(extended, "outdated", lambda: called.append("brew"))
    for args in (["network", "--probe"], ["brew", "--outdated"]):
        result = runner.invoke(cli.app, [*args, "--json"])
        assert result.exit_code == 1 and "--allow-network" in result.stdout
    assert not called and not (root / "Images").exists()
