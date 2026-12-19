import json
import os
from pathlib import Path

import pytest

from macagent.execution.mutations import Mutations, Outcome, Plan
from macagent.security.paths import PolicyError
from macagent.storage.state import StateStore
from macagent.tools.contracts import RunContext, ToolSpec
from macagent.tools.registry import ToolRegistry
from macagent.workflows.runner import preview, run_workflow
from macagent.workflows.schema import ScopedStep, parse_workflow


class Runner:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def __call__(
        self,
        argv: tuple[str, ...],
        spec: ToolSpec,
        context: RunContext,
        *,
        allow_empty_exit_one: bool = False,
    ) -> str:
        self.calls.append(argv)
        return ""


def _approve(engine: Mutations, plan: Plan) -> Outcome:
    challenge = engine.offer(plan, interactive=True)
    return engine.execute(plan, f"approve {challenge.code}", interactive=True)


def _deny_read(step: ScopedStep) -> None:
    raise PolicyError("Sensitive read not approved.")


def test_workflow_schema_rejects_unknown_tool_risk_and_extra_arguments() -> None:
    steps = [
        {"kind": "diagnostic", "risk": "read_only", "tool": "shell"},
        {
            "kind": "mutation",
            "risk": "read_only",
            "operation": "mkdir",
            "target": "out",
            "root": "/a",
        },
        {"kind": "diagnostic", "risk": "read_only", "tool": "disk", "command": "anything"},
        {"kind": "find", "risk": "sensitive_read", "root": "/a", "query": '" OR *'},
    ]
    for step in steps:
        with pytest.raises(PolicyError):
            parse_workflow(json.dumps({"version": 1, "steps": [step]}))
    with pytest.raises(PolicyError):
        parse_workflow('{"version":2,"steps":[]}')


def _definition(root: Path) -> str:
    return json.dumps(
        {
            "version": 1,
            "steps": [
                {
                    "kind": "mutation",
                    "risk": "reversible",
                    "operation": "mkdir",
                    "root": str(root),
                    "target": "sorted",
                },
                {
                    "kind": "mutation",
                    "risk": "reversible",
                    "operation": "move",
                    "root": str(root),
                    "target": "file.txt",
                    "destination": "sorted/file.txt",
                },
            ],
        }
    )


def test_saved_workflow_preview_and_approved_steps_recheck_state(tmp_path: Path) -> None:
    home = tmp_path.resolve()
    root = home / "work"
    root.mkdir(mode=0o700)
    source = root / "file.txt"
    source.write_bytes(b"fixture")
    store = StateStore(home, os.geteuid())
    store.save_workflow("sort", _definition(root))
    saved = parse_workflow(store.workflow("sort"))
    assert preview(saved, home, os.geteuid())["version"] == 1 and source.exists()
    assert not (root / "sorted").exists() and not store.journal.history()
    engine = Mutations(home, "Darwin")
    ran = run_workflow(saved, ToolRegistry(), engine, _approve, _deny_read, interactive=True)
    assert ran.status == "ok" and len(ran.steps) == 2
    assert (root / "sorted" / "file.txt").read_bytes() == b"fixture"
    assert len(store.journal.history()) == 2
    second = run_workflow(saved, ToolRegistry(), engine, _approve, _deny_read, interactive=True)
    assert second.status == "error" and len(second.steps) == 1
    assert len(store.journal.history()) == 2
    assert store.delete_workflow("sort") and store.workflows() == []


def test_noninteractive_and_mcp_fail_before_any_native_step(tmp_path: Path) -> None:
    home = tmp_path.resolve()
    root = home / "work"
    root.mkdir()
    workflow = parse_workflow(_definition(root))
    engine = Mutations(home, "Darwin")
    runner = Runner()
    with pytest.raises(PolicyError, match="interactive"):
        run_workflow(
            workflow, ToolRegistry(runner), engine, _approve, _deny_read, interactive=False
        )
    with pytest.raises(PolicyError, match="not authorized"):
        run_workflow(
            workflow,
            ToolRegistry(runner),
            engine,
            _approve,
            _deny_read,
            interactive=True,
            origin="mcp",
        )
    assert runner.calls == [] and not engine.journal.directory.exists() and not list(root.iterdir())


def test_sensitive_read_denial_stops_before_read_or_later_mutation(tmp_path: Path) -> None:
    home = tmp_path.resolve()
    root = home / "work"
    root.mkdir()
    workflow = parse_workflow(
        json.dumps(
            {
                "version": 1,
                "steps": [
                    {"kind": "duplicates", "risk": "sensitive_read", "root": str(root)},
                    {
                        "kind": "mutation",
                        "risk": "reversible",
                        "operation": "mkdir",
                        "root": str(root),
                        "target": "done",
                    },
                ],
            }
        )
    )
    engine = Mutations(home, "Darwin")
    result = run_workflow(workflow, ToolRegistry(), engine, _approve, _deny_read, interactive=True)
    assert (
        result.status == "error" and result.steps[0].status == "denied" and len(result.steps) == 1
    )
    assert not list(root.iterdir()) and not engine.journal.directory.exists()


def test_workflow_denies_replaced_symlink_and_preserves_new_target(tmp_path: Path) -> None:
    home = tmp_path.resolve()
    root = home / "work"
    root.mkdir()
    outside = home / "outside"
    outside.mkdir()
    (outside / "file.txt").write_bytes(b"keep")
    workflow = parse_workflow(
        json.dumps(
            {
                "version": 1,
                "steps": [
                    {
                        "kind": "mutation",
                        "risk": "reversible",
                        "operation": "move",
                        "root": str(root),
                        "target": "folder/file.txt",
                        "destination": "new.txt",
                    },
                ],
            }
        )
    )
    (root / "folder").symlink_to(outside, target_is_directory=True)
    engine = Mutations(home, "Darwin")
    result = run_workflow(workflow, ToolRegistry(), engine, _approve, _deny_read, interactive=True)
    assert result.status == "error" and not engine.journal.directory.exists()
    assert (outside / "file.txt").read_bytes() == b"keep" and not (root / "new.txt").exists()


def test_failed_diagnostic_stops_workflow(tmp_path: Path) -> None:
    workflow = parse_workflow(
        '{"version":1,"steps":[{"kind":"diagnostic","risk":"read_only","tool":"disk"},{"kind":"diagnostic","risk":"read_only","tool":"battery"}]}'
    )
    runner = Runner()
    engine = Mutations(tmp_path.resolve(), "Darwin")
    result = run_workflow(
        workflow, ToolRegistry(runner), engine, _approve, _deny_read, interactive=False
    )
    assert result.status == "error" and len(result.steps) == 1
    assert runner.calls == [("/bin/df", "-kP", "/")]


def test_sensitive_workflow_revalidates_root_after_approval(tmp_path: Path) -> None:
    home = tmp_path.resolve()
    root = home / "work"
    root.mkdir()
    workflow = parse_workflow(
        json.dumps(
            {
                "version": 1,
                "steps": [
                    {"kind": "duplicates", "risk": "sensitive_read", "root": str(root)},
                ],
            }
        )
    )

    def replace_root(step: ScopedStep) -> None:
        root.rename(home / "old")
        root.mkdir()

    engine = Mutations(home, "Darwin")
    result = run_workflow(
        workflow, ToolRegistry(), engine, _approve, replace_root, interactive=True
    )
    assert result.status == "error" and "scope changed" in result.steps[0].detail
    assert not engine.journal.directory.exists()
