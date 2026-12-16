import asyncio
import platform
import sys
from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.text import Text

from macagent import diagnostics
from macagent.agent.context import Mode
from macagent.agent.loop import AgentReport, run_agent
from macagent.config import DEFAULT_MODELS, ConfigError, Configuration, credential, load_config
from macagent.diagnostics import Diagnosis, DoctorReport
from macagent.providers.http import HTTPProvider
from macagent.tools.contracts import RunContext, ToolIssue, ToolResult
from macagent.tools.registry import ToolRegistry

app = typer.Typer(no_args_is_help=True, add_completion=False)
JsonOption = Annotated[bool, typer.Option("--json", help="Output a machine-readable report.")]


def _issue(console: Console, label: str, issue: ToolIssue) -> None:
    console.print(Text(f"{label} [{issue.code}]: {issue.message}", style="yellow"))


def _show_check(console: Console, check: ToolResult) -> None:
    if check.error is not None:
        _issue(console, check.tool, check.error)
        return
    console.print(Text(f"{check.tool}: {check.observation}", style="bold"))
    console.print(Text(f"  Source: {check.source}"))
    for key, value in check.evidence.items():
        console.print(Text(f"  {key}: {value}"))
    for limitation in check.limitations:
        console.print(Text(f"  {limitation}"))
    for step in check.next_steps:
        console.print(Text(f"  Next step: {step}"))


def _show_doctor(console: Console, report: DoctorReport) -> None:
    if report.system is not None and report.system.error is None:
        _show_check(console, report.system)
    for dependency in report.dependencies:
        state = "available" if dependency.executable else "missing or inaccessible"
        console.print(Text(f"{dependency.path}: {state}"))
    for check in report.access_checks:
        if check.error is not None:
            _issue(console, check.tool, check.error)
        else:
            console.print(Text(f"{check.tool}: native access check passed"))
    for provider, state in report.providers.items():
        console.print(Text(f"{provider}: {state}"))


def _render(report: Diagnosis | DoctorReport, as_json: bool) -> None:
    if as_json:
        typer.echo(report.model_dump_json())
    else:
        console = Console()
        title = "diagnose" if isinstance(report, Diagnosis) else "doctor"
        console.print(Text(f"MacAgent {title} — {report.status}", style="bold"))
        if report.error is not None:
            _issue(console, "OS", report.error)
        elif isinstance(report, Diagnosis):
            for check in report.checks:
                _show_check(console, check)
        else:
            _show_doctor(console, report)
        for limitation in report.limitations:
            console.print(Text(limitation))
    if report.status != "ok":
        raise typer.Exit(2 if report.status == "unsupported" else 1)


def doctor(as_json: JsonOption = False) -> None:
    """Check macOS compatibility, native dependencies, and access."""
    _render(diagnostics.doctor(ToolRegistry(), diagnostics.host_os()), as_json)


def diagnose(as_json: JsonOption = False) -> None:
    """Collect a read-only snapshot of this Mac."""
    _render(diagnostics.diagnose(ToolRegistry(), diagnostics.host_os()), as_json)


app.command()(doctor)
app.command()(diagnose)


def _agent_command(
    query: str,
    mode: Mode,
    as_json: bool,
    provider: str | None,
    model: str | None,
    local_only: bool,
    allow_cloud: bool,
) -> None:
    try:
        saved = load_config()
        selection = provider if provider is not None else saved.provider
        override = (
            model if model is not None else saved.model if selection == saved.provider else None
        )
        chosen = Configuration.model_validate({"provider": selection, "model": override})
        key = credential(chosen.provider, local_only, allow_cloud)
        adapter = HTTPProvider(
            chosen.provider, chosen.model or DEFAULT_MODELS[chosen.provider], key
        )
        console = Console(stderr=True)
        try:
            cwd = Path.cwd()
        except OSError:
            cwd = None
        report = asyncio.run(
            run_agent(
                query,
                mode,
                adapter,
                ToolRegistry(),
                RunContext(os_name=diagnostics.host_os()),
                cwd=cwd,
                home=Path.home(),
                os_version=platform.mac_ver()[0],
                local_only=local_only,
                allow_cloud=allow_cloud,
                progress=None if as_json else lambda value: console.print(Text(value, style="dim")),
            )
        )
    except ValidationError:
        report = AgentReport(mode=mode, status="error", issue="Invalid provider or model option.")
    except ConfigError as error:
        report = AgentReport(mode=mode, status="error", issue=str(error))
    except KeyboardInterrupt:
        report = AgentReport(mode=mode, status="cancelled", issue="Diagnostic run cancelled.")
    if as_json:
        typer.echo(report.model_dump_json())
    else:
        output = Console()
        if report.answer:
            output.print(Text(report.answer))
        for tool, code in report.unavailable.items():
            output.print(Text(f"{tool} [{code}]: evidence unavailable.", style="yellow"))
        if report.issue:
            output.print(Text(report.issue, style="yellow"))
    if report.status == "cancelled":
        raise typer.Exit(130)
    if report.status in {"partial", "error"}:
        raise typer.Exit(1)


ProviderOption = Annotated[str | None, typer.Option(help="ollama, openai, or anthropic.")]
ModelOption = Annotated[str | None, typer.Option(help="Override the configured model.")]
LocalOption = Annotated[bool, typer.Option("--local-only", help="Deny all cloud adapters.")]
CloudOption = Annotated[
    bool, typer.Option("--allow-cloud", help="Share minimized context this run.")
]


def ask(
    query: str,
    as_json: JsonOption = False,
    provider: ProviderOption = None,
    model: ModelOption = None,
    local_only: LocalOption = False,
    allow_cloud: CloudOption = False,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Plan checks without running them.")
    ] = False,
) -> None:
    """Answer a diagnostic question using local evidence."""
    _agent_command(
        query, "plan" if dry_run else "ask", as_json, provider, model, local_only, allow_cloud
    )


def plan(
    query: str,
    as_json: JsonOption = False,
    provider: ProviderOption = None,
    model: ModelOption = None,
    local_only: LocalOption = False,
    allow_cloud: CloudOption = False,
) -> None:
    """Propose diagnostic checks without running them."""
    _agent_command(query, "plan", as_json, provider, model, local_only, allow_cloud)


app.command()(ask)
app.command()(plan)


def main() -> None:
    args = sys.argv[1:]
    if (
        args
        and not args[0].startswith("-")
        and args[0] not in {"ask", "plan", "doctor", "diagnose"}
    ):
        args.insert(0, "ask")
    app(args=args)
