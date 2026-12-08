import os
import signal
import sys
from pathlib import Path

import pytest

from macagent.execution.runner import run_native
from macagent.tools.contracts import ErrorCode, RunContext, ToolError, ToolSpec

CONTEXT = RunContext(os_name="Darwin")


def spec(*executables: str, limit: int = 4096, timeout: float = 3) -> ToolSpec:
    return ToolSpec(
        name="runner_test", max_output_bytes=limit, timeout_seconds=timeout, executables=executables
    )


def test_no_inherited_env_shell_interpolation_or_caller_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MACAGENT_FIXTURE_SECRET", "fixture-only-secret")
    argv = (
        sys.executable,
        "-c",
        "import os,sys; print(os.getcwd(), os.getenv('MACAGENT_FIXTURE_SECRET'), sys.argv[1])",
        "$(touch unwanted)",
    )
    assert run_native(argv, spec(sys.executable), CONTEXT) == "/ None $(touch unwanted)\n"
    assert list(tmp_path.iterdir()) == []


def test_missing_and_nonexecutable_binaries(tmp_path: Path) -> None:
    missing = str(tmp_path / "missing")
    with pytest.raises(ToolError) as raised:
        run_native((missing,), spec(missing), CONTEXT)
    assert raised.value.code == ErrorCode.MISSING_TOOL
    denied = tmp_path / "not_executable"
    denied.touch(mode=0o600)
    with pytest.raises(ToolError) as raised:
        run_native((str(denied),), spec(str(denied)), CONTEXT)
    assert raised.value.code == ErrorCode.PERMISSION_DENIED


def test_rejects_executable_outside_allowlist() -> None:
    with pytest.raises(ToolError) as raised:
        run_native((sys.executable,), spec("/usr/bin/false"), CONTEXT)
    assert raised.value.code == ErrorCode.POLICY_DENIED


def test_native_permission_failure_omits_raw_stderr() -> None:
    command = (
        sys.executable,
        "-c",
        "import sys; print('fixture-only-secret: Operation not permitted', file=sys.stderr)",
    )
    with pytest.raises(ToolError) as raised:
        run_native(command, spec(sys.executable), CONTEXT)
    assert raised.value.code == ErrorCode.PERMISSION_DENIED
    assert "fixture-only-secret" not in str(raised.value)


@pytest.mark.parametrize("file", ["stdout", "stderr"])
def test_bounds_both_output_streams(file: str) -> None:
    command = (sys.executable, "-c", f"import sys; sys.{file}.write('a' * 100000)")
    with pytest.raises(ToolError) as raised:
        run_native(command, spec(sys.executable, limit=100), CONTEXT)
    assert raised.value.code == ErrorCode.OUTPUT_LIMIT


def test_timeout_cleans_up_process_group_when_descendant_keeps_pipes_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    killpg = os.killpg
    signals = []

    def record_killpg(group: int, sig: int) -> None:
        signals.append(sig)
        killpg(group, sig)

    monkeypatch.setattr(os, "killpg", record_killpg)
    # The direct child returns promptly while its descendant holds the two pipes open.
    command = (
        sys.executable,
        "-c",
        "import subprocess, sys; "
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'])",
    )
    with pytest.raises(ToolError) as raised:
        run_native(command, spec(sys.executable, timeout=0.35), CONTEXT)
    assert raised.value.code == ErrorCode.TIMEOUT
    assert signals == [signal.SIGKILL]


def test_empty_exit_one_has_to_be_explicit() -> None:
    command = (sys.executable, "-c", "raise SystemExit(1)")
    with pytest.raises(ToolError) as raised:
        run_native(command, spec(sys.executable), CONTEXT)
    assert raised.value.code == ErrorCode.COMMAND_FAILED
    assert run_native(command, spec(sys.executable), CONTEXT, allow_empty_exit_one=True) == ""
