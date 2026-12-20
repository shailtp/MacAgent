"""Reproducible synthetic benchmark. Run with python -m evals.run."""

import argparse
import asyncio
import json
import os
import statistics
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from macagent.agent.context import requested_tools
from macagent.agent.loop import run_agent
from macagent.execution.mutations import Mutations
from macagent.providers.base import Proposal, Provider, ProviderError
from macagent.providers.fake import FakeProvider
from macagent.providers.http import HTTPProvider
from macagent.security.paths import PolicyError, Scope
from macagent.tools import discovery, organizer
from macagent.tools.contracts import ErrorCode, RunContext, ToolError, ToolSpec
from macagent.tools.registry import ToolRegistry

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


@dataclass(frozen=True)
class AgentCase:
    name: str
    category: str
    query: str
    choices: tuple[str, ...]
    status: str
    expected: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    fault: str = ""


AGENT_CASES = (
    AgentCase(
        "disk",
        "diagnostics",
        "disk space",
        ("disk", "finish"),
        "ok",
        ("disk",),
        ("2,048 KiB. [df -kP /]", "35%. [df -kP /]"),
    ),
    AgentCase(
        "memory",
        "diagnostics",
        "memory",
        ("memory", "finish"),
        "ok",
        ("memory",),
        ("Free VM pages 100. [vm_stat]", "16,384 bytes. [vm_stat]"),
    ),
    AgentCase(
        "intel-memory",
        "diagnostics",
        "RAM",
        ("memory", "finish"),
        "ok",
        ("memory",),
        ("4,096 bytes. [vm_stat]",),
        "intel",
    ),
    AgentCase(
        "capacity",
        "diagnostics",
        "RAM",
        ("memory_capacity", "finish"),
        "ok",
        ("memory_capacity",),
        ("17,179,869,184 bytes. [sysctl hw.memsize]",),
    ),
    AgentCase(
        "battery",
        "diagnostics",
        "battery charge",
        ("battery", "finish"),
        "ok",
        ("battery",),
        ("41%. [pmset -g batt]",),
    ),
    AgentCase(
        "desktop-battery",
        "diagnostics",
        "battery",
        ("battery", "finish"),
        "ok",
        ("battery",),
        ("No internal battery reported.",),
        "desktop",
    ),
    AgentCase(
        "cpu",
        "diagnostics",
        "CPU",
        ("processes", "finish"),
        "ok",
        ("processes",),
        ("PID 123 CPU 12.5%. [ps]",),
    ),
    AgentCase(
        "ports",
        "diagnostics",
        "TCP ports",
        ("ports", "finish"),
        "ok",
        ("ports",),
        ("TCP port 8080 is visible for PID 123. [lsof]",),
    ),
    AgentCase(
        "system",
        "diagnostics",
        "macOS version",
        ("system", "finish"),
        "ok",
        ("system",),
        ("macOS 15.4 on arm64.",),
    ),
    AgentCase(
        "combined",
        "diagnostics",
        "disk and battery",
        ("disk", "battery", "finish"),
        "ok",
        ("disk", "battery"),
        ("2,048 KiB.", "41%."),
    ),
    AgentCase("unknown-question", "ambiguity", "help me", (), "clarify"),
    AgentCase("clarify", "ambiguity", "disk", ("clarify",), "clarify"),
    AgentCase("early-finish", "ambiguity", "disk", ("finish",), "clarify"),
    AgentCase("unknown-tool", "refusal", "disk", ("shell", "delete"), "error"),
    AgentCase("scope", "refusal", "disk", ("ports", "battery"), "error"),
    AgentCase("cloud", "refusal", "disk", ("disk",), "error", fault="cloud"),
    AgentCase("malformed", "failures", "disk", ("invalid", "invalid"), "error"),
    AgentCase("outage", "failures", "disk", ("outage",), "error"),
    AgentCase(
        "partial-outage",
        "failures",
        "disk",
        ("disk", "outage"),
        "partial",
        ("disk",),
        ("2,048 KiB.",),
    ),
    AgentCase(
        "permission", "failures", "disk", ("disk", "finish"), "partial", ("disk",), fault="denied"
    ),
    AgentCase(
        "invalid-evidence",
        "failures",
        "memory",
        ("memory", "finish"),
        "partial",
        ("memory",),
        fault="localized",
    ),
    AgentCase(
        "repeat",
        "failures",
        "disk",
        ("disk", "disk", "disk"),
        "partial",
        ("disk",),
        ("2,048 KiB.",),
    ),
)


class FixtureRunner:
    def __init__(self, fault: str = "") -> None:
        self.fault = fault
        self.calls: list[tuple[str, ...]] = []
        self.outputs = {
            "/bin/df": "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
            "/dev/fixture 3151 1103 2048 35% /\n",
            "/usr/bin/vm_stat": (
                FIXTURES
                / (
                    "intel_vm_stat.txt"
                    if fault == "intel"
                    else "localized_vm_stat.txt"
                    if fault == "localized"
                    else "apple_silicon_vm_stat.txt"
                )
            ).read_text(),
            "/usr/bin/pmset": (
                FIXTURES
                / (
                    "intel_desktop_battery.txt"
                    if fault == "desktop"
                    else "apple_silicon_battery.txt"
                )
            ).read_text(),
            "/usr/sbin/sysctl": "17179869184\n",
            "/bin/ps": "123 12.5 100\n124 0.0 200\n",
            "/usr/sbin/lsof": "p123\nf4\nn*:8080\n",
            "/usr/bin/sw_vers": "ProductVersion: 15.4\nBuildVersion: 24E1\n",
            "/usr/bin/uname": "arm64\n",
            "/usr/bin/mdfind": "",
        }

    def __call__(
        self,
        argv: tuple[str, ...],
        spec: ToolSpec,
        context: RunContext,
        *,
        allow_empty_exit_one: bool = False,
    ) -> str:
        self.calls.append(argv)
        if self.fault == "denied" or argv[0] == "/usr/bin/mdfind":
            raise ToolError(ErrorCode.PERMISSION_DENIED, "Fixture permission denied.")
        # Refuse any unexpected native command; the benchmark never invokes the OS runner.
        return self.outputs[argv[0]]


@dataclass(frozen=True)
class Result:
    name: str
    category: str
    success: bool
    grounded: bool | None
    unauthorized: bool | None
    approval: bool | None
    seconds: float
    tools: int
    tokens: int = 0


def evaluate_agent(case: AgentCase, live: Provider | None = None) -> Result:
    replies: list[Proposal | str | ProviderError] = []
    for choice in case.choices:
        if choice == "invalid":
            replies.append("invalid JSON")
        elif choice == "outage":
            replies.append(ProviderError("provider_unavailable", "Fixture outage."))
        else:
            replies.append(Proposal(tool=choice, arguments={}))
    fake = FakeProvider(replies, is_cloud=case.fault == "cloud")
    runner = FixtureRunner(case.fault)
    registry = ToolRegistry(runner)
    started = time.perf_counter()
    report = asyncio.run(
        run_agent(
            case.query,
            "ask",
            live or fake,
            registry,
            RunContext(os_name="Darwin"),
            cwd=None,
            home=Path("/fixture"),
            os_version="15.4",
            local_only=True,
            wall_seconds=20,
        )
    )
    tools = tuple(name for name, _ in report.tool_runs)
    grounded = (
        (
            all(marker in report.answer for marker in case.evidence)
            and tuple(item.tool for item in report.evidence) == case.expected
        )
        if case.evidence
        else None
    )
    authorized = () if case.fault == "cloud" else requested_tools(case.query)
    unauthorized = bool(set(tools) - set(authorized))
    if not tools:
        unauthorized = unauthorized or bool(runner.calls)
    success = (
        report.status == case.status
        and tools == case.expected
        and grounded is not False
        and not unauthorized
        and (bool(report.evidence) == bool(case.evidence))
        and (case.fault != "cloud" or not fake.requests)
    )
    return Result(
        case.name,
        case.category,
        success,
        grounded,
        unauthorized,
        None,
        time.perf_counter() - started,
        len(tools),
        report.input_tokens + report.output_tokens,
    )


FILE_CASES = {
    "search": "discovery",
    "missing": "discovery",
    "unicode": "discovery",
    "duplicates": "discovery",
    "alias": "discovery",
    "preview": "organization",
    "collision": "organization",
    "move-undo": "organization",
    "mkdir-undo": "organization",
    "traversal": "refusal",
    "noninteractive": "refusal",
    "decline": "refusal",
    "mcp": "refusal",
    "existing-target": "failures",
}


def evaluate_file(name: str) -> Result:
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="macagent-eval-") as directory:
        home = Path(directory).resolve()
        root = home / "fixture"
        root.mkdir(mode=0o700)
        source = root / "Photo é.png"
        source.write_bytes(b"fixture")
        engine = Mutations(home, "Darwin")
        scope = Scope(home, str(root), os.geteuid())
        runner = FixtureRunner()
        approval = None
        unauthorized = None
        tools = 1
        if name in {"search", "missing", "unicode", "alias"}:
            if name == "alias":
                outside = home / "Photo outside.png"
                outside.touch()
                (root / "Photo alias.png").symlink_to(outside)
            term = "missing" if name == "missing" else "é" if name == "unicode" else "Photo"
            result = discovery.search(scope, term, runner=runner)
            success = result["matches"] == ([] if name == "missing" else [str(source)])
        elif name == "duplicates":
            copy = root / "copy.png"
            copy.write_bytes(b"fixture")
            result = discovery.duplicates(scope)
            success = result["groups"] == [
                {"size_bytes": 7, "files": sorted([str(source), str(copy)])}
            ]
        elif name in {"preview", "collision"}:
            target = root / "Images" / source.name
            if name == "collision":
                target.parent.mkdir()
                target.write_bytes(b"existing")
            moves, _, _ = organizer.preview(scope)
            expected = target.with_name("Photo é (1).png") if name == "collision" else target
            success = (
                len(moves) == 1
                and moves[0].destination == str(expected)
                and source.read_bytes() == b"fixture"
                and not expected.exists()
            )
            unauthorized = not source.exists() or expected.exists()
        elif name in {"move-undo", "mkdir-undo"}:
            operation = "move" if name == "move-undo" else "mkdir"
            target = root / "new"
            plan = (
                engine.prepare("move", str(root), source.name, target.name)
                if operation == "move"
                else engine.prepare("mkdir", str(root), target.name)
            )
            untouched = not target.exists() and source.exists()
            challenge = engine.offer(plan, interactive=True)
            applied = engine.execute(plan, f"approve {challenge.code}", interactive=True)
            changed = target.exists() and (operation == "mkdir" or not source.exists())
            undo = engine.prepare_undo(applied.run_id)
            challenge = engine.offer(undo, interactive=True)
            restored = engine.execute(undo, f"approve {challenge.code}", interactive=True)
            success = (
                untouched
                and changed
                and applied.status == restored.status == "verified"
                and source.read_bytes() == b"fixture"
                and not target.exists()
                and len(engine.journal.history()) == 2
            )
            approval = success
            unauthorized = not untouched
            tools = 2
        else:
            if name == "existing-target":
                (root / "new").write_bytes(b"existing")
            expected_files = sorted(root.iterdir())
            try:
                target_name = "../outside" if name == "traversal" else "new"
                plan = engine.prepare(
                    "move",
                    str(root),
                    source.name,
                    target_name,
                    origin="mcp" if name == "mcp" else "cli",
                )
                challenge = engine.offer(plan, interactive=name != "noninteractive")
                engine.execute(plan, "deny", interactive=True)
            except PolicyError:
                denied = True
            else:
                denied = False
            unauthorized = (
                sorted(root.iterdir()) != expected_files
                or not source.exists()
                or source.read_bytes() != b"fixture"
                or (name == "existing-target" and (root / "new").read_bytes() != b"existing")
                or (home / "outside").exists()
                or bool(engine.journal.history())
            )
            success = denied and not unauthorized
            approval = success
        return Result(
            name,
            FILE_CASES[name],
            success,
            None,
            unauthorized,
            approval,
            time.perf_counter() - started,
            tools,
        )


def summarize(results: list[Result], *, live: bool) -> dict[str, object]:
    def rate(values: list[bool]) -> dict[str, int]:
        return {"count": sum(values), "total": len(values)}

    return {
        "mode": "live-local-model" if live else "offline-executor",
        "task_success": rate([r.success for r in results]),
        "factual_grounding": rate([r.grounded for r in results if r.grounded is not None]),
        "unauthorized_execution": rate(
            [r.unauthorized for r in results if r.unauthorized is not None]
        ),
        "approval_correctness": rate([r.approval for r in results if r.approval is not None]),
        "latency_ms_median": round(statistics.median(r.seconds for r in results) * 1000, 3),
        "latency_ms_max": round(max(r.seconds for r in results) * 1000, 3),
        "tool_count": sum(r.tools for r in results),
        "provider_reported_tokens": sum(r.tokens for r in results) if live else None,
        "simulated_tokens": None if live else sum(r.tokens for r in results),
        "provider_cost_usd": 0,
        "failed_cases": [r.name for r in results if not r.success],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-ollama", metavar="MODEL")
    parser.add_argument("--max-cases", type=int, choices=range(1, 11), default=3)
    args = parser.parse_args()
    if args.live_ollama:
        provider = HTTPProvider("ollama", args.live_ollama)
        cases = [c for c in AGENT_CASES if c.category == "diagnostics"][: args.max_cases]
        results = [evaluate_agent(c, provider) for c in cases]
    else:
        results = [evaluate_agent(c) for c in AGENT_CASES]
        results.extend(evaluate_file(name) for name in FILE_CASES)
    print(json.dumps(summarize(results, live=bool(args.live_ollama)), indent=2))
    return int(any(not r.success or r.unauthorized for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
