import os
import re
import unicodedata
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from macagent.security.paths import PolicyError, Scope
from macagent.tools import desktop
from macagent.tools.contracts import RiskLevel
from macagent.tools.discovery import local_file, validate_term

TextValue = Annotated[str, StringConstraints(min_length=1, max_length=4096)]
DiagnosticName = Literal[
    "system",
    "memory",
    "memory_capacity",
    "processes",
    "disk",
    "battery",
    "ports",
    "network",
    "homebrew",
]


class StepBase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class DiagnosticStep(StepBase):
    kind: Literal["diagnostic"]
    risk: Literal["read_only"]
    tool: DiagnosticName


class FindStep(StepBase):
    kind: Literal["find"]
    risk: Literal["sensitive_read"]
    root: TextValue
    query: TextValue

    @model_validator(mode="after")
    def literal_query(self) -> Self:
        try:
            validate_term(self.query)
        except PolicyError as error:
            raise ValueError(str(error)) from None
        return self


class DuplicatesStep(StepBase):
    kind: Literal["duplicates"]
    risk: Literal["sensitive_read"]
    root: TextValue


class PortStep(StepBase):
    kind: Literal["port"]
    risk: Literal["read_only"]
    port: int = Field(ge=1, le=65535)


class MutationStep(StepBase):
    kind: Literal["mutation"]
    risk: Literal["reversible", "high_risk"]
    operation: Literal["mkdir", "move", "trash", "terminate", "reveal"]
    root: TextValue
    target: TextValue
    destination: TextValue | None = None

    @model_validator(mode="after")
    def declared_risk_and_arguments(self) -> Self:
        expected = (
            RiskLevel.HIGH_RISK
            if self.operation in {"terminate", "reveal"}
            else RiskLevel.REVERSIBLE
        )
        if self.risk != expected or (self.destination is not None) != (self.operation == "move"):
            raise ValueError("Workflow action risk or destination is incorrect.")
        if self.operation == "terminate" and (
            re.fullmatch(r"[1-9][0-9]{0,9}", self.target) is None
            or not 2 <= int(self.target) < 2**31
        ):
            raise ValueError("A process step needs a valid positive PID.")
        return self


class DesktopStep(StepBase):
    kind: Literal["desktop"]
    risk: Literal["high_risk"]
    operation: Literal["launch", "run_shortcut"]
    target: TextValue

    @model_validator(mode="after")
    def safe_target(self) -> Self:
        if any(unicodedata.category(char).startswith("C") for char in self.target):
            raise ValueError("Desktop targets must be printable.")
        try:
            if self.operation == "launch":
                desktop.application_candidates(self.target)
            else:
                desktop.shortcut_identifier(self.target)
        except PolicyError as error:
            raise ValueError(str(error)) from None
        return self


ScopedStep = FindStep | DuplicatesStep
Step = Annotated[
    DiagnosticStep | FindStep | DuplicatesStep | PortStep | MutationStep | DesktopStep,
    Field(discriminator="kind"),
]


class Workflow(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    version: Literal[1]
    steps: tuple[Step, ...] = Field(min_length=1, max_length=20)

    @field_validator("version", mode="before")
    @classmethod
    def exact_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("The workflow version must be an integer.")
        return value

    def validate_scopes(self, home: Path, uid: int) -> None:
        for step in self.steps:
            if isinstance(step, (FindStep, DuplicatesStep, MutationStep)):
                scope = Scope(home, step.root, uid)
                if isinstance(step, MutationStep) and step.operation != "terminate":
                    scope.target(step.target)
                    if step.destination is not None:
                        scope.target(step.destination)


def parse_workflow(document: str) -> Workflow:
    if len(document.encode("utf-8", errors="replace")) > 32768:
        raise PolicyError("Workflow definition exceeds 32 KiB.")
    try:
        return Workflow.model_validate_json(document)
    except ValidationError:
        raise PolicyError("Invalid workflow version, step, argument, or declared risk.") from None


def load_workflow_file(path: Path, uid: int) -> Workflow:
    try:
        path = path.absolute()
        if (
            path.suffix.casefold() != ".json"
            or path.resolve(strict=True) != path
            or any(
                unicodedata.normalize("NFKC", part).casefold().startswith(".")
                or unicodedata.normalize("NFKC", part).casefold() in {"library", "applications"}
                for part in path.parts
            )
        ):
            raise PolicyError("Use a local JSON definition outside hidden or protected locations.")
        before = path.lstat()
        if not local_file(before) or before.st_uid != uid or before.st_size > 32768:
            raise PolicyError(
                "Select a local, user-owned JSON workflow file no larger than 32 KiB."
            )
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        with os.fdopen(fd, "rb") as stream:
            after = os.fstat(stream.fileno())
            if (before.st_dev, before.st_ino, before.st_mtime_ns) != (
                after.st_dev,
                after.st_ino,
                after.st_mtime_ns,
            ):
                raise PolicyError("The workflow file changed during inspection.")
            if not local_file(after) or after.st_uid != uid:
                raise PolicyError("The workflow file is no longer a local regular file.")
            data = stream.read(32769).decode("utf-8")
            final = os.fstat(stream.fileno())
            if (final.st_mtime_ns, final.st_size) != (after.st_mtime_ns, after.st_size):
                raise PolicyError("The workflow file changed while being read.")
    except (OSError, UnicodeError):
        raise PolicyError("Could not read the local workflow definition.") from None
    return parse_workflow(data)
