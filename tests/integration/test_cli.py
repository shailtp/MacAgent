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
    allow_empty_exit_one: bool = False,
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
    monkeypatch.setattr(cli, "account_home", lambda: tmp_path.resolve())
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


def test_session_cli_opt_in_rechecks_live_state_and_persists_no_observation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from macagent.config import Configuration
    from macagent.providers.base import Proposal
    from macagent.providers.fake import FakeProvider

    home = tmp_path.resolve()
    monkeypatch.setattr(cli, "account_home", lambda: home)
    monkeypatch.setattr(diagnostics, "host_os", lambda: "Darwin")
    monkeypatch.setattr(cli, "load_config", Configuration)
    available = [123_456, 654_321, 999_999]

    def native(
        argv: tuple[str, ...],
        spec: ToolSpec,
        context: RunContext,
        *,
        allow_empty_exit_one: bool = False,
    ) -> str:
        free = available.pop(0)
        return (
            "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
            f"/dev/disk1 1000000 1 {free} 2% /\n"
        )

    def provider(*args: object) -> FakeProvider:
        return FakeProvider(
            [Proposal(tool="disk", arguments={}), Proposal(tool="finish", arguments={})]
        )

    monkeypatch.setattr(cli, "HTTPProvider", provider)
    monkeypatch.setattr(cli, "ToolRegistry", lambda: ToolRegistry(native))
    runner = CliRunner()
    normal = runner.invoke(cli.app, ["ask", "disk space", "--json"])
    assert normal.exit_code == 0, normal.output
    assert not (home / ".macagent").exists()
    first = runner.invoke(
        cli.app, ["ask", "disk space fixture-private", "--session", "work", "--json"]
    )
    second = runner.invoke(cli.app, ["ask", "check again", "--session", "work", "--json"])
    assert first.exit_code == second.exit_code == 0, (first.output, second.output)
    assert "654,321" in json.loads(first.stdout)["answer"]
    assert "999,999" in json.loads(second.stdout)["answer"]
    exported = runner.invoke(cli.app, ["data", "export", "--json"])
    assert exported.exit_code == 0, exported.output
    assert "fixture-private" not in exported.stdout and "654321" not in exported.stdout
    assert len(json.loads(exported.stdout)["runs"]) == 2
    session = runner.invoke(cli.app, ["session", "show", "work", "--json"])
    assert len(json.loads(session.stdout)["runs"]) == 2
    cleared = runner.invoke(cli.app, ["session", "delete", "work", "--json"])
    assert json.loads(cleared.stdout)["deleted"] is True


def test_workflow_and_preference_cli_review_export_and_denial(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path.resolve()
    monkeypatch.setattr(cli, "account_home", lambda: home)
    monkeypatch.setattr(diagnostics, "host_os", lambda: "Darwin")
    root = home / "folder"
    root.mkdir(mode=0o700)
    workflow = home / "workflow.json"
    workflow.write_text(
        json.dumps(
            {
                "version": 1,
                "steps": [
                    {
                        "kind": "mutation",
                        "risk": "reversible",
                        "operation": "mkdir",
                        "root": str(root),
                        "target": "output",
                    },
                ],
            }
        )
    )
    runner = CliRunner()
    saved = runner.invoke(cli.app, ["workflow", "save", "example", str(workflow), "--json"])
    assert saved.exit_code == 0, saved.output
    preview = runner.invoke(cli.app, ["workflow", "run", "example", "--dry-run", "--json"])
    assert preview.exit_code == 0 and json.loads(preview.stdout)["steps"][0]["operation"] == "mkdir"
    denied = runner.invoke(
        cli.app, ["workflow", "run", "example", "--json"], input="approve anything\n"
    )
    assert denied.exit_code == 1 and "interactive approval" in denied.stdout
    assert not (root / "output").exists()
    result = runner.invoke(cli.app, ["config", "set", "model", "llama3.2", "--json"])
    assert result.exit_code == 0, result.output
    result = runner.invoke(cli.app, ["config", "list", "--json"])
    assert json.loads(result.stdout)["saved"] == {"model": "llama3.2"}
    denied = runner.invoke(cli.app, ["data", "clear", "workflows", "--json"], input="yes\n")
    assert denied.exit_code == 1 and "interactive terminal" in denied.stdout
    deleted = runner.invoke(cli.app, ["workflow", "delete", "example", "--json"])
    assert deleted.exit_code == 0 and json.loads(deleted.stdout)["deleted"]


def test_shell_init_and_no_color_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from macagent.shell.zsh import SCRIPT

    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setattr(cli, "account_home", lambda: tmp_path.resolve())
    runner = CliRunner()
    first = runner.invoke(cli.app, ["shell", "init", "zsh"])
    second = runner.invoke(cli.app, ["shell", "init", "zsh"])
    assert first.exit_code == second.exit_code == 0 and first.stdout == second.stdout == SCRIPT
    colorless = runner.invoke(cli.app, ["--no-color", "config", "list"])
    assert colorless.exit_code == 0 and "\x1b[" not in colorless.stdout
    assert not (tmp_path / ".zshrc").exists() and not (tmp_path / ".macagent").exists()


def test_read_only_workflow_records_only_step_metadata(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    home = tmp_path.resolve()
    monkeypatch.setattr(cli, "account_home", lambda: home)
    monkeypatch.setattr(diagnostics, "host_os", lambda: "Darwin")
    workflow = home / "disk.json"
    workflow.write_text(
        '{"version":1,"steps":[{"kind":"diagnostic","risk":"read_only","tool":"disk"}]}'
    )

    def native(
        argv: tuple[str, ...],
        spec: ToolSpec,
        context: RunContext,
        *,
        allow_empty_exit_one: bool = False,
    ) -> str:
        assert argv == ("/bin/df", "-kP", "/")
        return (
            "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
            "/dev/disk1 1000000 1 876543 2% /\n"
        )

    monkeypatch.setattr(cli, "ToolRegistry", lambda: ToolRegistry(native))
    runner = CliRunner()
    saved = runner.invoke(cli.app, ["workflow", "save", "space", str(workflow), "--json"])
    assert saved.exit_code == 0, saved.output
    output = runner.invoke(cli.app, ["workflow", "run", "space", "--json"])
    assert output.exit_code == 0, output.output
    assert json.loads(output.stdout)["steps"][0]["result"]["evidence"]["available_kib"] == 876543
    exported = runner.invoke(cli.app, ["data", "export", "--json"])
    data = json.loads(exported.stdout)
    assert data["runs"][0]["workflow"] == "space" and data["tool_runs"][0]["tool"] == "disk"
    assert "876543" not in exported.stdout


def test_release_demo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the CLI approval and journal path with only disposable files."""
    import secrets

    from typer import testing

    from evals.run import FixtureRunner
    from macagent.config import Configuration
    from macagent.providers.base import Proposal, ProviderError
    from macagent.providers.fake import FakeProvider
    from macagent.security.paths import Scope
    from macagent.tools import discovery

    home = tmp_path.resolve()
    root = home / "demo"
    root.mkdir(mode=0o700)
    source = root / "Screenshot demo.png"
    source.write_bytes(b"demo fixture")
    destination = root / "reviewed.png"
    monkeypatch.setattr(cli, "account_home", lambda: home)
    monkeypatch.setattr(diagnostics, "host_os", lambda: "Darwin")
    monkeypatch.setattr(cli, "load_config", Configuration)
    monkeypatch.setattr(cli, "ToolRegistry", lambda: ToolRegistry(FixtureRunner()))
    # Emulate a terminal and a deterministic displayed challenge only in the test.
    monkeypatch.setattr(testing._NamedTextIOWrapper, "isatty", lambda _: True)
    monkeypatch.setattr(secrets, "token_hex", lambda _: "aabbccdd")
    original_search = discovery.search

    def search(scope: Scope, query: str) -> dict[str, object]:
        return original_search(scope, query, runner=FixtureRunner())

    monkeypatch.setattr(discovery, "search", search)
    fake = FakeProvider(
        [Proposal(tool="disk", arguments={}), Proposal(tool="finish", arguments={})]
    )
    monkeypatch.setattr(cli, "HTTPProvider", lambda *_: fake)
    runner = CliRunner()
    diagnosed = runner.invoke(cli.app, ["ask", "disk", "--local-only", "--json"])
    assert diagnosed.exit_code == 0, diagnosed.output
    assert "2,048 KiB." in json.loads(diagnosed.stdout)["answer"]
    found = runner.invoke(cli.app, ["find", "Screenshot", "--root", str(root), "--json"])
    assert found.exit_code == 0 and json.loads(found.stdout)["matches"] == [str(source)]

    args = ["mutate", "move", source.name, destination.name, "--root", str(root), "--json"]
    preview = runner.invoke(cli.app, [*args, "--dry-run"])
    assert preview.exit_code == 0 and source.exists() and not destination.exists()
    moved = runner.invoke(cli.app, args, input="approve aabbccdd\n")
    assert moved.exit_code == 0, moved.output
    run_id = json.loads(moved.stdout)["run_id"]
    assert destination.read_bytes() == b"demo fixture" and not source.exists()
    restored = runner.invoke(cli.app, ["undo", run_id, "--json"], input="approve aabbccdd\n")
    assert restored.exit_code == 0, restored.output
    assert source.read_bytes() == b"demo fixture" and not destination.exists()
    history = runner.invoke(cli.app, ["history", "--json"])
    assert history.exit_code == 0 and len(json.loads(history.stdout)) == 2
    denied = runner.invoke(
        cli.app, ["mutate", "mkdir", "../outside", "--root", str(root), "--dry-run", "--json"]
    )
    assert denied.exit_code == 1 and not (home / "outside").exists()

    outage = FakeProvider([ProviderError("provider_unavailable", "Fixture outage.")])
    monkeypatch.setattr(cli, "HTTPProvider", lambda *_: outage)
    failed = runner.invoke(cli.app, ["ask", "disk", "--local-only", "--json"])
    assert failed.exit_code == 1 and json.loads(failed.stdout)["issue"] == "Fixture outage."
