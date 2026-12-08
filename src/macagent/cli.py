from typing import Annotated

import typer
from rich.console import Console
from rich.text import Text

from macagent import diagnostics
from macagent.diagnostics import Diagnosis, DoctorReport
from macagent.tools.contracts import ToolIssue, ToolResult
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
