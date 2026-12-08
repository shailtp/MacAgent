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
