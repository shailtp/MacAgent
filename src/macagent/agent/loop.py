import asyncio
from collections.abc import Callable
from contextlib import aclosing
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from macagent.agent.context import Mode, messages_for, requested_tools
from macagent.agent.evidence import Evidence, observed
from macagent.providers.base import Message, Proposal, Provider, ProviderError, Usage
from macagent.tools.contracts import RiskLevel, RunContext, ToolCall
from macagent.tools.registry import ToolRegistry

Status = Literal["ok", "partial", "clarify", "error", "cancelled"]
MAX_TURNS = 10
MAX_REQUESTS = 11
MAX_TOKENS_PER_REQUEST = 128
MAX_USAGE_TOKENS = 18_000
MAX_CONSECUTIVE_FAILURES = 2


class AgentReport(BaseModel):
    mode: Mode
    status: Status = "ok"
    answer: str = ""
    issue: str | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    tool_runs: list[tuple[str, str]] = Field(default_factory=list)
    planned: list[str] = Field(default_factory=list)
    unavailable: dict[str, str] = Field(default_factory=dict)
    input_tokens: int = 0
    output_tokens: int = 0


async def _proposal(provider: Provider, messages: tuple[Message, ...]) -> tuple[str, Usage | None]:
    data = ""
    async with aclosing(provider.stream(messages, MAX_TOKENS_PER_REQUEST)) as chunks:
        async for chunk in chunks:
            data += chunk.text
            if len(data.encode("utf-8", errors="replace")) > 2048:
                raise ProviderError("provider_output_limit", "The model proposal exceeded 2 KiB.")
            if chunk.done:
                return data, chunk.usage
    raise ProviderError("provider_protocol", "The provider did not finish its response.")


def _finish(report: AgentReport, status: Status, issue: str | None = None) -> AgentReport:
    report.status = status
    report.issue = issue
    if report.mode == "plan" and report.planned:
        report.answer = "Proposed read-only checks: " + ", ".join(report.planned) + "."
    elif report.evidence:
        lines = [
            f"{text} [{item.source}]" for item in report.evidence for text in item.observations
        ]
        if any(item.tool == "memory" for item in report.evidence):
            lines.append("Free VM pages alone do not measure memory pressure.")
        lines.append("Compare snapshots over time before drawing conclusions about a slowdown.")
        report.answer = "\n".join(lines)
    elif status == "clarify":
        report.answer = "Ask about a specific area such as memory, disk, battery, or network state."
    else:
        report.answer = "No diagnostic evidence was collected."
    return report


async def run_agent(
    query: str,
    mode: Mode,
    provider: Provider,
    registry: ToolRegistry,
    context: RunContext,
    *,
    cwd: Path | None,
    home: Path,
    os_version: str,
    local_only: bool = False,
    allow_cloud: bool = False,
    wall_seconds: float = 60,
    progress: Callable[[str], None] | None = None,
    previous_topics: tuple[str, ...] = (),
) -> AgentReport:
    report = AgentReport(mode=mode)
    if provider.is_cloud and (local_only or not allow_cloud):
        return _finish(report, "error", "Cloud execution was denied by policy.")
    if context.os_name != "Darwin":
        return _finish(report, "error", "MacAgent diagnostics require macOS.")
    if not query.strip() or len(query) > 4096:
        return _finish(report, "error", "Enter a diagnostic question of up to 4096 characters.")
    requested = requested_tools(query, previous_topics)
    specs = {spec.name: spec for spec in registry.specs if spec.risk == RiskLevel.READ_ONLY}
    allowed = tuple(name for name in requested if name in specs)
    report.topics = list(allowed)
    if not allowed:
        return _finish(report, "clarify")
    history: list[tuple[str, str]] = []
    seen: set[str] = set()
    failures = requests = 0
    retried = False
    timer = asyncio.get_running_loop()
    deadline = timer.time() + wall_seconds
    try:
        async with asyncio.timeout_at(deadline):
            while len(history) < MAX_TURNS and requests < MAX_REQUESTS:
                if progress is not None:
                    progress("Waiting for a diagnostic proposal.")
                messages = messages_for(mode, cwd, home, os_version, allowed, history)
                requests += 1
                try:
                    raw, usage = await _proposal(provider, messages)
                except ProviderError as error:
                    if error.retryable and not retried and requests < MAX_REQUESTS:
                        retried = True
                        if progress is not None:
                            progress("Retrying the selected provider once.")
                        await asyncio.sleep(0.15)
                        continue
                    return _finish(report, "partial" if seen else "error", str(error))
                if usage is not None:
                    report.input_tokens += usage.input_tokens
                    report.output_tokens += usage.output_tokens
                    if (
                        usage.output_tokens > MAX_TOKENS_PER_REQUEST
                        or report.input_tokens + report.output_tokens > MAX_USAGE_TOKENS
                    ):
                        return _finish(
                            report, "partial" if seen else "error", "Model token limit reached."
                        )
                try:
                    proposal = Proposal.model_validate_json(raw)
                    call = ToolCall(name=proposal.tool)
                except ValidationError:
                    history.append(("proposal", "malformed"))
                    failures += 1
                else:
                    if call.name == "clarify":
                        return _finish(report, "partial" if seen else "clarify")
                    if call.name == "finish":
                        if not seen:
                            return _finish(report, "clarify")
                        return _finish(report, "partial" if report.unavailable else "ok")
                    if call.name not in allowed:
                        history.append(("proposal", "outside_scope"))
                        failures += 1
                    elif call.name in seen:
                        history.append((call.name, "duplicate"))
                        failures += 1
                    else:
                        seen.add(call.name)
                        if progress is not None:
                            progress(f"{'Planning' if mode == 'plan' else 'Checking'} {call.name}.")
                        if mode == "plan":
                            report.planned.append(call.name)
                            report.tool_runs.append((call.name, "proposed"))
                            history.append((call.name, "proposed"))
                            failures = 0
                        else:
                            result = registry.execute(
                                call, context, timeout_seconds=deadline - timer.time()
                            )
                            item = observed(call.name, result)
                            if item is None:
                                report.unavailable[call.name] = (
                                    result.error.code.value if result.error else "invalid_evidence"
                                )
                                report.tool_runs.append((call.name, "unavailable"))
                                history.append((call.name, "unavailable"))
                                failures += 1
                            else:
                                report.evidence.append(item)
                                report.tool_runs.append((call.name, "observed"))
                                if progress is not None:
                                    for text in item.observations:
                                        progress(f"{text} [{item.source}]")
                                history.append((call.name, "observed"))
                                failures = 0
                if failures >= MAX_CONSECUTIVE_FAILURES:
                    return _finish(
                        report,
                        "partial" if report.evidence else "error",
                        "Stopped after repeated invalid or unavailable checks.",
                    )
    except TimeoutError:
        return _finish(
            report, "partial" if seen else "error", "The diagnostic time budget expired."
        )
    except (asyncio.CancelledError, KeyboardInterrupt):
        return _finish(report, "cancelled", "Diagnostic run cancelled.")
    return _finish(report, "partial" if seen else "error", "The diagnostic step limit was reached.")
