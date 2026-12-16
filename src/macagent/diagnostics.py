import os
import platform
from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, Field

from macagent.tools.contracts import ErrorCode, RunContext, ToolCall, ToolIssue, ToolResult
from macagent.tools.registry import SUPPORTED_OS_MESSAGE, ToolRegistry


class DependencyCheck(BaseModel):
    path: str
    executable: bool


class AccessCheck(BaseModel):
    tool: str
    error: ToolIssue | None = None


class DoctorReport(BaseModel):
    os_name: str
    status: Literal["ok", "partial", "unsupported"]
    error: ToolIssue | None = None
    system: ToolResult | None = None
    dependencies: list[DependencyCheck] = Field(default_factory=list)
    access_checks: list[AccessCheck] = Field(default_factory=list)
    providers: dict[str, str] = Field(default_factory=dict)
    limitations: tuple[str, ...] = ()


class Diagnosis(BaseModel):
    status: Literal["ok", "partial", "unsupported"]
    error: ToolIssue | None = None
    checks: list[ToolResult] = Field(default_factory=list)
    limitations: tuple[str, ...] = ()


def _executable(path: str) -> bool:
    return os.path.isfile(path) and os.access(path, os.X_OK)


def diagnose(registry: ToolRegistry, os_name: str) -> Diagnosis:
    if os_name != "Darwin":
        return Diagnosis(status="unsupported", error=_unsupported())
    context = RunContext(os_name=os_name)
    checks = [registry.execute(ToolCall(name=spec.name), context) for spec in registry.specs]
    return Diagnosis(
        status="partial" if any(check.error for check in checks) else "ok",
        checks=checks,
        limitations=(
            "This is a single local snapshot. Compare observations over time "
            "before drawing conclusions.",
        ),
    )


def doctor(
    registry: ToolRegistry,
    os_name: str,
    executable: Callable[[str], bool] = _executable,
) -> DoctorReport:
    if os_name != "Darwin":
        return DoctorReport(os_name=os_name, status="unsupported", error=_unsupported())
    snapshot = diagnose(registry, os_name)
    dependencies = [
        DependencyCheck(path=path, executable=executable(path))
        for spec in registry.specs
        for path in spec.executables
    ]
    has_ollama = any(
        executable(path)
        for path in (
            "/opt/homebrew/bin/ollama",
            "/usr/local/bin/ollama",
            "/Applications/Ollama.app/Contents/Resources/ollama",
        )
    )
    return DoctorReport(
        os_name=os_name,
        status=(
            "partial"
            if snapshot.status == "partial" or any(not item.executable for item in dependencies)
            else "ok"
        ),
        system=next(check for check in snapshot.checks if check.tool == "system"),
        dependencies=dependencies,
        access_checks=[
            AccessCheck(tool=check.tool, error=check.error) for check in snapshot.checks
        ],
        providers={
            "ollama": (
                "installed in a standard path" if has_ollama else "not detected in standard paths"
            ),
            "cloud": "OpenAI and Anthropic require per-run opt-in and an environment key",
        },
        limitations=(
            "Provider availability is based on local files. No service is contacted.",
            "Access checks describe this invocation and can vary by terminal or sandbox.",
        ),
    )


def host_os() -> str:
    return platform.system()


def _unsupported() -> ToolIssue:
    return ToolIssue(code=ErrorCode.UNSUPPORTED_OS, message=SUPPORTED_OS_MESSAGE)
