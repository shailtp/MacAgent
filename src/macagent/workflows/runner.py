import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from macagent.execution.mutations import Mutations, Outcome, Plan
from macagent.security.paths import PolicyError, Scope
from macagent.tools import discovery, extended
from macagent.tools.contracts import RunContext, ToolCall, ToolError
from macagent.tools.registry import ToolRegistry
from macagent.workflows.schema import (
    DesktopStep,
    DiagnosticStep,
    DuplicatesStep,
    FindStep,
    MutationStep,
    PortStep,
    ScopedStep,
    Step,
    Workflow,
    parse_workflow,
)

ReviewAction = Callable[[Mutations, Plan], Outcome]
ReviewRead = Callable[[ScopedStep], None]


class StepResult(BaseModel):
    tool: str
    status: str
    detail: str = ""
    result: dict[str, Any] = Field(default_factory=dict)


class WorkflowReport(BaseModel):
    status: str = "ok"
    steps: list[StepResult] = Field(default_factory=list)


def _name(step: Step) -> str:
    if isinstance(step, DiagnosticStep):
        return step.tool
    if isinstance(step, (MutationStep, DesktopStep)):
        return step.operation
    return step.kind


def preview(workflow: Workflow, home: Path, uid: int) -> dict[str, object]:
    workflow = parse_workflow(workflow.model_dump_json())
    workflow.validate_scopes(home, uid)
    return {
        "version": workflow.version,
        "steps": [step.model_dump(mode="json") for step in workflow.steps],
        "limitations": "Execution rechecks each step's live target and permissions before acting.",
    }


def run_workflow(
    workflow: Workflow,
    registry: ToolRegistry,
    engine: Mutations,
    review_action: ReviewAction,
    review_read: ReviewRead,
    *,
    interactive: bool,
    origin: str = "cli",
    progress: Callable[[str], None] | None = None,
) -> WorkflowReport:
    if (
        origin != "cli"
        or engine.os_name != "Darwin"
        or engine.uid == 0
        or os.getuid() != engine.uid
    ):
        raise PolicyError("This workflow execution route or account is not authorized.")
    workflow = parse_workflow(workflow.model_dump_json())
    workflow.validate_scopes(engine.home, engine.uid)
    if not interactive and any(step.risk != "read_only" for step in workflow.steps):
        raise PolicyError(
            "Workflows with sensitive or mutating steps require interactive approval."
        )
    report = WorkflowReport()
    for position, step in enumerate(workflow.steps, 1):
        name = _name(step)
        if progress is not None:
            progress(f"Workflow step {position}/{len(workflow.steps)}: {name}")
        try:
            result = _execute_step(step, registry, engine, review_action, review_read)
        except (PolicyError, ToolError) as error:
            result = StepResult(
                tool=name,
                status="denied" if isinstance(error, PolicyError) else "error",
                detail=str(error),
            )
        except (OSError, sqlite3.Error):
            result = StepResult(
                tool=name, status="error", detail="The native operation was unavailable."
            )
        except KeyboardInterrupt:
            result = StepResult(tool=name, status="cancelled", detail="Workflow cancelled.")
        report.steps.append(result)
        if result.status not in {"ok", "verified"}:
            report.status = "cancelled" if result.status == "cancelled" else "error"
            break
    return report


def _execute_step(
    step: Step,
    registry: ToolRegistry,
    engine: Mutations,
    review_action: ReviewAction,
    review_read: ReviewRead,
) -> StepResult:
    if isinstance(step, DiagnosticStep):
        result = registry.execute(ToolCall(name=step.tool), RunContext(os_name=engine.os_name))
        return StepResult(
            tool=step.tool,
            status="error" if result.error else "ok",
            detail=result.error.message if result.error else "",
            result=result.model_dump(mode="json"),
        )
    if isinstance(step, PortStep):
        return StepResult(tool=step.kind, status="ok", result=extended.port_owner(step.port))
    if isinstance(step, (FindStep, DuplicatesStep)):
        scope = Scope(engine.home, step.root, engine.uid)
        with scope.directory(scope.root) as (_, before):
            reviewed_root = before.directory_key()
        review_read(step)
        with scope.directory(scope.root) as (_, after):
            if after.directory_key() != reviewed_root:
                raise PolicyError("The sensitive-read scope changed during approval.")
        data = (
            discovery.search(scope, step.query)
            if isinstance(step, FindStep)
            else discovery.duplicates(scope)
        )
        return StepResult(tool=step.kind, status="ok", result=data)
    if isinstance(step, MutationStep):
        plan = engine.prepare(step.operation, step.root, step.target, step.destination)
    else:
        plan = engine.prepare_desktop(step.operation, step.target)
    if plan.risk != step.risk:
        raise PolicyError("The workflow's declared risk differs from the current policy.")
    outcome = review_action(engine, plan)
    return StepResult(
        tool=step.operation,
        status=outcome.status,
        detail=outcome.detail,
        result={"run_id": outcome.run_id},
    )
