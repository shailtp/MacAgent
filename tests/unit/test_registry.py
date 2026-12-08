from pathlib import Path

import pytest

from macagent.diagnostics import diagnose, doctor
from macagent.tools.contracts import ErrorCode, RunContext, ToolCall, ToolError, ToolSpec
from macagent.tools.registry import ToolRegistry

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

EXPECTED_COMMANDS = {
    ("/usr/bin/sw_vers",): "ProductName:\tmacOS\nProductVersion:\t14.7.2\nBuildVersion:\t23H311\n",
    ("/usr/bin/uname", "-m"): "arm64\n",
    ("/usr/bin/vm_stat",): (FIXTURES / "apple_silicon_vm_stat.txt").read_text(),
    ("/usr/sbin/sysctl", "-n", "hw.memsize"): "17179869184\n",
    ("/bin/ps", "-A", "-o", "pid=,pcpu=,rss="): "12 27.5 50000\n90 2.1 10000\n",
    (
        "/bin/df",
        "-kP",
        "/",
    ): "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/disk1 90 10 20 33% /\n",
    ("/usr/bin/pmset", "-g", "batt"): (FIXTURES / "apple_silicon_battery.txt").read_text(),
    ("/usr/sbin/lsof", "-nP", "-a", "-iTCP", "-sTCP:LISTEN", "-Fpn"): "p12\nf1\nn*:8080\n",
    ("/usr/sbin/scutil", "--nwi"): (FIXTURES / "network.txt").read_text(),
}


class FixtureRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.commands = EXPECTED_COMMANDS.copy()
        self.denied: set[str] = set()

    def __call__(
        self,
        argv: tuple[str, ...],
        spec: ToolSpec,
        context: RunContext,
        *,
        allow_empty_exit_one: bool = False
    ) -> str:
        assert argv[0] in spec.executables
        assert context.cwd == "/"
        assert allow_empty_exit_one == (argv[0] == "/usr/sbin/lsof")
        self.calls.append(argv)
        if spec.name in self.denied:
            raise ToolError(ErrorCode.PERMISSION_DENIED, "macOS denied access to this evidence.")
        return self.commands[argv]


def test_only_fixed_read_only_commands_run_from_any_cwd(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from macagent.tools import native

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(native, "BREW_ROOTS", ())
    runner = FixtureRunner()
    registry = ToolRegistry(runner)
    result = diagnose(registry, "Darwin")
    assert result.status == "ok"
    assert runner.calls == list(EXPECTED_COMMANDS)
    assert all(tool.risk == "read_only" for tool in registry.specs)
    assert all(check.observation and check.source and check.evidence for check in result.checks)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("arch", ["arm64", "x86_64"])
def test_system_reports_macos_and_architecture(arch: str) -> None:
    runner = FixtureRunner()
    runner.commands[("/usr/bin/uname", "-m")] = arch + "\n"
    result = ToolRegistry(runner).execute(ToolCall(name="system"), RunContext(os_name="Darwin"))
    assert result.evidence == {
        "version": "14.7.2",
        "build": "23H311",
        "reported_architecture": arch,
    }


def test_rejections_do_not_execute_commands() -> None:
    runner = FixtureRunner()
    registry = ToolRegistry(runner)
    context = RunContext(os_name="Darwin")
    unknown = registry.execute(ToolCall(name="untrusted-name"), context)
    extra = registry.execute(ToolCall(name="ports", arguments={"argv": ["sudo"]}), context)
    assert unknown.error is not None and unknown.error.code == ErrorCode.UNKNOWN_TOOL
    assert extra.error is not None and extra.error.code == ErrorCode.INVALID_ARGUMENTS
    assert "untrusted-name" not in unknown.model_dump_json()
    assert "sudo" not in extra.model_dump_json()
    report = diagnose(registry, "Linux")
    assert report.status == "unsupported"
    assert report.error is not None and report.error.code == ErrorCode.UNSUPPORTED_OS
    assert doctor(registry, "Windows").status == "unsupported"
    assert not runner.calls


def test_partial_failure_preserves_good_evidence_and_doctor_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from macagent.tools import native

    monkeypatch.setattr(native, "BREW_ROOTS", ())
    runner = FixtureRunner()
    runner.denied.add("memory_capacity")
    runner.commands[("/usr/sbin/scutil", "--nwi")] = "unexpected localized output\n"
    registry = ToolRegistry(runner)
    snapshot = diagnose(registry, "Darwin")
    by_tool = {check.tool: check for check in snapshot.checks}
    assert snapshot.status == "partial"
    assert by_tool["memory"].evidence["page_size_bytes"] == 16384
    for tool, code in [
        ("memory_capacity", ErrorCode.PERMISSION_DENIED),
        ("network", ErrorCode.MALFORMED_OUTPUT),
    ]:
        error = by_tool[tool].error
        assert error is not None and error.code == code
    report = doctor(registry, "Darwin", lambda path: path != "/bin/ps")
    assert report.status == "partial"
    assert not next(item for item in report.dependencies if item.path == "/bin/ps").executable
    assert report.providers["ollama"] == "installed in a standard path"
    assert "physical_memory_bytes" not in report.model_dump_json()
