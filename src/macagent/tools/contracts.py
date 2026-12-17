from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class RiskLevel(StrEnum):
    READ_ONLY = "read_only"
    SENSITIVE_READ = "sensitive_read"
    REVERSIBLE = "reversible"
    HIGH_RISK = "high_risk"
    IRREVERSIBLE = "irreversible"


class ErrorCode(StrEnum):
    UNKNOWN_TOOL = "unknown_tool"
    INVALID_ARGUMENTS = "invalid_arguments"
    POLICY_DENIED = "policy_denied"
    UNSUPPORTED_OS = "unsupported_os"
    MISSING_TOOL = "missing_tool"
    PERMISSION_DENIED = "permission_denied"
    TIMEOUT = "timeout"
    OUTPUT_LIMIT = "output_limit"
    MALFORMED_OUTPUT = "malformed_output"
    UNAVAILABLE = "unavailable"
    COMMAND_FAILED = "command_failed"


class ToolError(Exception):
    """An error with a fixed, user-facing message and no raw command output."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class ToolSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    risk: RiskLevel = RiskLevel.READ_ONLY
    max_output_bytes: int = Field(gt=0)
    timeout_seconds: float = Field(gt=0, allow_inf_nan=False)
    executables: tuple[str, ...] = ()


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name: str
    arguments: dict[str, JsonValue] = Field(default_factory=dict)


class NoArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    os_name: str
    cwd: Literal["/"] = "/"


class ToolIssue(BaseModel):
    code: ErrorCode
    message: str


class ToolResult(BaseModel):
    tool: str
    source: str = ""
    observation: str = ""
    evidence: dict[str, JsonValue] = Field(default_factory=dict)
    limitations: tuple[str, ...] = ()
    next_steps: tuple[str, ...] = ()
    error: ToolIssue | None = None
