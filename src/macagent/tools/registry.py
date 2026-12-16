import errno
from dataclasses import dataclass

from pydantic import ValidationError

from macagent.execution.runner import NativeRunner, run_native
from macagent.tools import native
from macagent.tools.contracts import (
    ErrorCode,
    NoArguments,
    RiskLevel,
    RunContext,
    ToolCall,
    ToolError,
    ToolIssue,
    ToolResult,
    ToolSpec,
)

SUPPORTED_OS_MESSAGE = "MacAgent diagnostics require macOS."


@dataclass(frozen=True)
class RegisteredTool:
    spec: ToolSpec
    reader: native.Reader
    arguments: type[NoArguments] = NoArguments


def _command(
    name: str,
    argv: tuple[str, ...],
    parser: native.Parser,
    *,
    max_output_bytes: int = 8192,
    allow_empty_exit_one: bool = False,
) -> RegisteredTool:
    return RegisteredTool(
        ToolSpec(
            name=name, max_output_bytes=max_output_bytes, timeout_seconds=3, executables=(argv[0],)
        ),
        native.command(argv, parser, allow_empty_exit_one=allow_empty_exit_one),
    )


_TOOLS = (
    RegisteredTool(
        ToolSpec(
            name="system",
            max_output_bytes=4096,
            timeout_seconds=2,
            executables=("/usr/bin/sw_vers", "/usr/bin/uname"),
        ),
        native.system,
    ),
    _command("memory", ("/usr/bin/vm_stat",), native.memory_pages),
    _command("memory_capacity", ("/usr/sbin/sysctl", "-n", "hw.memsize"), native.memory_capacity),
    _command(
        "processes",
        ("/bin/ps", "-A", "-o", "pid=,pcpu=,rss="),
        native.processes,
        max_output_bytes=262144,
    ),
    _command("disk", ("/bin/df", "-kP", "/"), native.disk),
    _command("battery", ("/usr/bin/pmset", "-g", "batt"), native.battery),
    _command(
        "ports",
        ("/usr/sbin/lsof", "-nP", "-a", "-iTCP", "-sTCP:LISTEN", "-Fpn"),
        native.ports,
        max_output_bytes=131072,
        allow_empty_exit_one=True,
    ),
    RegisteredTool(
        ToolSpec(
            name="network",
            max_output_bytes=8192,
            timeout_seconds=3,
            executables=("/usr/sbin/scutil",),
        ),
        native.network_state,
    ),
    RegisteredTool(
        ToolSpec(name="homebrew", max_output_bytes=131072, timeout_seconds=2), native.homebrew
    ),
)


class ToolRegistry:
    def __init__(self, runner: NativeRunner = run_native) -> None:
        self._tools = {tool.spec.name: tool for tool in _TOOLS}
        self._runner = runner

    @property
    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(tool.spec for tool in self._tools.values())

    def execute(
        self, call: ToolCall, context: RunContext, *, timeout_seconds: float | None = None
    ) -> ToolResult:
        """Reject unknown tools, arguments, and risk before calling an executor."""
        tool = self._tools.get(call.name)
        if tool is None:
            # Omit untrusted names from messages and result rendering.
            return _failure("unknown", ErrorCode.UNKNOWN_TOOL, "This tool is not registered.")
        name = tool.spec.name
        if context.os_name != "Darwin":
            return _failure(name, ErrorCode.UNSUPPORTED_OS, SUPPORTED_OS_MESSAGE)
        if tool.spec.risk != RiskLevel.READ_ONLY:
            return _failure(name, ErrorCode.POLICY_DENIED, "Only read-only tools are enabled.")
        try:
            tool.arguments.model_validate(call.arguments)
        except ValidationError:
            return _failure(
                name, ErrorCode.INVALID_ARGUMENTS, "This diagnostic accepts no arguments."
            )
        spec = tool.spec
        if timeout_seconds is not None:
            if timeout_seconds <= 0:
                return _failure(name, ErrorCode.TIMEOUT, "The diagnostic time budget expired.")
            spec = spec.model_copy(
                update={"timeout_seconds": min(spec.timeout_seconds, timeout_seconds)}
            )
        try:
            result = tool.reader(self._runner, spec, context)
        except ToolError as error:
            return _failure(name, error.code, str(error))
        except PermissionError:
            return _failure(
                name, ErrorCode.PERMISSION_DENIED, "macOS denied access to this evidence."
            )
        except OSError as error:
            if error.errno in {errno.ELOOP, errno.ENOTDIR}:
                return _failure(
                    name, ErrorCode.UNAVAILABLE, "An inventory path is not a local directory."
                )
            return _failure(name, ErrorCode.UNAVAILABLE, "Could not read local inventory.")
        if len(result.model_dump_json().encode("utf-8")) > tool.spec.max_output_bytes:
            return _failure(
                name, ErrorCode.OUTPUT_LIMIT, "The diagnostic report exceeded its output limit."
            )
        return result


def _failure(name: str, code: ErrorCode, message: str) -> ToolResult:
    return ToolResult(tool=name, error=ToolIssue(code=code, message=message))
