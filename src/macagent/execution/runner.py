import os
import pwd
import selectors
import signal
import subprocess
import time
from contextlib import suppress
from typing import Protocol

from macagent.tools.contracts import ErrorCode, RunContext, ToolError, ToolSpec

_NATIVE_ENV = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "C", "LC_ALL": "C"}


class NativeRunner(Protocol):
    def __call__(
        self,
        argv: tuple[str, ...],
        spec: ToolSpec,
        context: RunContext,
        *,
        allow_empty_exit_one: bool = False,
    ) -> str: ...


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ToolError(ErrorCode.TIMEOUT, "The native command timed out.")
    return remaining


def _capture(child: subprocess.Popen[bytes], limit: int, deadline: float) -> tuple[bytes, bytes]:
    stdout, stderr = child.stdout, child.stderr
    if stdout is None or stderr is None:
        raise ToolError(ErrorCode.COMMAND_FAILED, "Native command capture could not start.")
    buffers = {stdout: bytearray(), stderr: bytearray()}
    total = 0
    with selectors.DefaultSelector() as selector:
        for stream in buffers:
            os.set_blocking(stream.fileno(), False)
            selector.register(stream, selectors.EVENT_READ)
        while selector.get_map():
            for key, _ in selector.select(_remaining(deadline)):
                _remaining(deadline)
                try:
                    chunk = os.read(key.fd, min(8192, limit - total + 1))
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(key.fd)
                    continue
                total += len(chunk)
                if total > limit:
                    raise ToolError(
                        ErrorCode.OUTPUT_LIMIT, "The native command exceeded its output limit."
                    )
                stream = stdout if key.fd == stdout.fileno() else stderr
                buffers[stream].extend(chunk)
    return bytes(buffers[stdout]), bytes(buffers[stderr])


def run_native(
    argv: tuple[str, ...],
    spec: ToolSpec,
    context: RunContext,
    *,
    allow_empty_exit_one: bool = False,
) -> str:
    if not argv or not argv[0].startswith("/") or argv[0] not in spec.executables:
        raise ToolError(ErrorCode.POLICY_DENIED, "The executable is outside this tool's allowlist.")
    deadline = time.monotonic() + spec.timeout_seconds
    environment = _NATIVE_ENV
    if argv[0] in {"/opt/homebrew/bin/brew", "/usr/local/bin/brew"}:
        environment = {
            **_NATIVE_ENV,
            "HOME": pwd.getpwuid(os.getuid()).pw_dir,
            "HOMEBREW_NO_AUTO_UPDATE": "1",
            "HOMEBREW_NO_ANALYTICS": "1",
            "HOMEBREW_NO_ENV_HINTS": "1",
        }
    try:
        child = subprocess.Popen(  # noqa: S603 -- fixed native argv from the tool registry
            argv,
            cwd=context.cwd,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            shell=False,
        )
    except FileNotFoundError:
        raise ToolError(ErrorCode.MISSING_TOOL, "A required macOS executable is missing.") from None
    except PermissionError:
        raise ToolError(
            ErrorCode.PERMISSION_DENIED, "macOS denied execution of the native command."
        ) from None
    except OSError:
        raise ToolError(ErrorCode.COMMAND_FAILED, "The native command could not start.") from None

    with child:
        try:
            stdout, stderr = _capture(child, spec.max_output_bytes, deadline)
            status = child.wait(timeout=_remaining(deadline))
        except BaseException as error:
            # The child may have exited while its descendants still hold the pipes.
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()
            if isinstance(error, subprocess.TimeoutExpired):
                raise ToolError(ErrorCode.TIMEOUT, "The native command timed out.") from None
            if isinstance(error, OSError):
                raise ToolError(
                    ErrorCode.COMMAND_FAILED, "Could not read the native command."
                ) from None
            raise

    if any(
        marker in stderr.lower() for marker in (b"permission denied", b"operation not permitted")
    ):
        raise ToolError(ErrorCode.PERMISSION_DENIED, "macOS denied access to this evidence.")
    if status == 1 and allow_empty_exit_one and not stdout and not stderr:
        return ""
    if status != 0:
        raise ToolError(ErrorCode.COMMAND_FAILED, "The native command exited unsuccessfully.")
    if stderr:
        raise ToolError(
            ErrorCode.UNAVAILABLE, "The native command reported a problem collecting evidence."
        )
    try:
        return stdout.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError(
            ErrorCode.MALFORMED_OUTPUT, "The native command returned invalid UTF-8."
        ) from None
