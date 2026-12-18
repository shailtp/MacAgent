import asyncio
import json
import os
import platform
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import asdict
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
from macagent.execution.mutations import Mutations, Outcome, Plan
from macagent.providers.http import HTTPProvider
from macagent.security.paths import PolicyError, Scope, account_home
from macagent.storage.journal import Journal
from macagent.tools import desktop, discovery, extended, organizer
from macagent.tools.contracts import RunContext, ToolCall, ToolError, ToolIssue, ToolResult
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


DryRunOption = Annotated[bool, typer.Option("--dry-run", help="Preview without executing.")]


def _show_mutation(data: dict[str, object], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=True))
    else:
        console = Console()
        for key, value in data.items():
            if value is not None:
                console.print(Text(f"{key}: {json.dumps(value, ensure_ascii=True)}"))


def _review(mutations: Mutations, plan: Plan, dry_run: bool, as_json: bool) -> None:
    preview: dict[str, object] = dict(plan.preview())
    if dry_run:
        _show_mutation(preview, as_json)
        return
    interactive = sys.stdin.isatty() and sys.stderr.isatty()
    challenge = mutations.offer(plan, interactive=interactive)
    console = Console(stderr=True)
    console.print(Text(json.dumps(preview, ensure_ascii=True, indent=2)))
    if plan.process is not None:
        console.print(Text("Sends SIGTERM to this process. Termination cannot be undone."))
    elif plan.action.operation.value in {"launch", "reveal", "run_shortcut"}:
        console.print(
            Text("This native request can change application state and has no automatic undo.")
        )
        if plan.action.operation.value == "run_shortcut":
            console.print(
                Text("The complete Shortcut may perform side effects, including network requests.")
            )
    console.print(Text(f"Type approve {challenge.code} within 60 seconds to continue."))
    response = sys.stdin.readline(128).rstrip("\r\n")
    result: Outcome = mutations.execute(plan, response, interactive=interactive)
    _show_mutation(
        {"run_id": result.run_id, "status": result.status, "detail": result.detail}, as_json
    )
    if result.status != "verified":
        raise typer.Exit(1)


def _mutation_error(error: Exception, as_json: bool) -> None:
    if isinstance(error, PolicyError):
        message = str(error)
    elif isinstance(error, PermissionError):
        message = (
            "macOS denied access. Review folder-specific Files and Folders access "
            "or choose another root."
        )
    else:
        message = "Local operation or journal failed."
    _show_mutation({"status": "error", "detail": message}, as_json)
    raise typer.Exit(1)


def mutate(
    operation: str,
    target: str,
    root: Annotated[str, typer.Option(help="Explicit directory scope.")],
    destination: Annotated[str | None, typer.Argument(help="New path for a move.")] = None,
    dry_run: DryRunOption = False,
    as_json: JsonOption = False,
) -> None:
    """Preview or approve mkdir, move, trash, or terminate."""
    try:
        if not dry_run and not (sys.stdin.isatty() and sys.stderr.isatty()):
            raise PolicyError("Mutation approval requires an interactive terminal.")
        mutations = Mutations(account_home(), diagnostics.host_os())
        _review(
            mutations, mutations.prepare(operation, root, target, destination), dry_run, as_json
        )
    except (PolicyError, OSError, sqlite3.Error) as error:
        _mutation_error(error, as_json)


def undo(run_id: str, dry_run: DryRunOption = False, as_json: JsonOption = False) -> None:
    """Preview or approve a verified inverse operation from the journal."""
    try:
        if not dry_run and not (sys.stdin.isatty() and sys.stderr.isatty()):
            raise PolicyError("Mutation approval requires an interactive terminal.")
        mutations = Mutations(account_home(), diagnostics.host_os())
        _review(mutations, mutations.prepare_undo(run_id), dry_run, as_json)
    except (PolicyError, OSError, sqlite3.Error) as error:
        _mutation_error(error, as_json)


def history(as_json: JsonOption = False) -> None:
    """Show recent redacted mutation audit records."""
    try:
        rows = Journal(account_home(), os.geteuid()).history()
        if as_json:
            typer.echo(json.dumps(rows, ensure_ascii=True))
        elif rows:
            for row in rows:
                typer.echo(
                    f"{row['run_id']}  {row['operation']}  {row['status']}  {row['detail'] or ''}"
                )
        else:
            typer.echo("No mutation runs recorded.")
    except (PolicyError, OSError, sqlite3.Error) as error:
        _mutation_error(error, as_json)


app.command()(mutate)
app.command()(undo)
app.command()(history)


RootOption = Annotated[str, typer.Option(help="Explicit existing directory under your home.")]
NetworkOption = Annotated[
    bool, typer.Option("--allow-network", help="Permit a disclosed external request.")
]


def _scope(root: str) -> Scope:
    if diagnostics.host_os() != "Darwin" or os.geteuid() == 0 or os.getuid() != os.geteuid():
        raise PolicyError("Use a standard macOS user account for native tools.")
    return Scope(account_home(), root, os.geteuid())


def _native_report(callback: Callable[[], dict[str, object]], as_json: bool) -> None:
    try:
        if diagnostics.host_os() != "Darwin":
            raise PolicyError("This tool requires macOS.")
        report = callback()
        if as_json:
            typer.echo(json.dumps(report, ensure_ascii=True))
        else:
            Console().print(Text(json.dumps(report, indent=2, ensure_ascii=False)))
    except ToolError as error:
        _show_mutation(
            {"status": "unavailable", "code": error.code.value, "detail": str(error)}, as_json
        )
        raise typer.Exit(1) from None
    except (PolicyError, OSError, sqlite3.Error) as error:
        _mutation_error(error, as_json)


def find(query: str, root: RootOption, as_json: JsonOption = False) -> None:
    """Find files by literal filename within a chosen directory."""
    _native_report(lambda: discovery.search(_scope(root), query), as_json)


def duplicates(root: RootOption, as_json: JsonOption = False) -> None:
    """Find duplicate regular files by size and SHA-256."""
    _native_report(lambda: discovery.duplicates(_scope(root)), as_json)


def organize(
    root: RootOption,
    apply: Annotated[bool, typer.Option("--apply", help="Review each proposed change.")] = False,
    as_json: JsonOption = False,
    dry_run: DryRunOption = False,
) -> None:
    """Preview Downloads organization, or approve each journaled move."""
    try:
        if apply and dry_run:
            raise PolicyError("Choose either --dry-run or --apply.")
        if apply and (as_json or not (sys.stdin.isatty() and sys.stderr.isatty())):
            raise PolicyError(
                "Applying organization requires an interactive terminal in text mode."
            )
        scope = _scope(root)
        moves, limited, skipped = organizer.preview(scope)
        report: dict[str, object] = {
            "moves": [asdict(move) for move in moves],
            "limited": limited,
            "skipped": skipped,
        }
        _show_mutation(report, as_json)
        if not apply:
            return
        engine = Mutations(scope.home, diagnostics.host_os())
        for move in moves:
            folder = scope.target(move.folder)
            try:
                with scope.directory(folder):
                    pass
            except FileNotFoundError:
                _review(engine, engine.prepare("mkdir", root, move.folder), False, False)
            _review(
                engine, engine.prepare("move", root, move.source, move.destination), False, False
            )
    except (PolicyError, OSError, sqlite3.Error) as error:
        _mutation_error(error, as_json)


def reveal(
    target: str, root: RootOption, dry_run: DryRunOption = False, as_json: JsonOption = False
) -> None:
    """Reveal a scoped file in Finder after approval."""
    mutate("reveal", target, root, dry_run=dry_run, as_json=as_json)


def _desktop_action(operation: str, target: str, dry_run: bool, as_json: bool) -> None:
    try:
        if not dry_run and not (sys.stdin.isatty() and sys.stderr.isatty()):
            raise PolicyError("Mutation approval requires an interactive terminal.")
        engine = Mutations(account_home(), diagnostics.host_os())
        _review(engine, engine.prepare_desktop(operation, target), dry_run, as_json)
    except (PolicyError, OSError, sqlite3.Error) as error:
        _mutation_error(error, as_json)


def launch(target: str, dry_run: DryRunOption = False, as_json: JsonOption = False) -> None:
    """Review and launch one installed application."""
    _desktop_action("launch", target, dry_run, as_json)


shortcuts_app = typer.Typer(no_args_is_help=True)


def shortcuts_list(as_json: JsonOption = False) -> None:
    """List local shortcuts and their exact identifiers."""
    _native_report(lambda: {"shortcuts": desktop.shortcut_list()}, as_json)


def shortcuts_run(
    identifier: str, dry_run: DryRunOption = False, as_json: JsonOption = False
) -> None:
    """Run an explicitly selected local shortcut after approval."""
    _desktop_action("run_shortcut", identifier, dry_run, as_json)


shortcuts_app.command("list")(shortcuts_list)
shortcuts_app.command("run")(shortcuts_run)
app.add_typer(shortcuts_app, name="shortcuts")


def port(number: int, as_json: JsonOption = False) -> None:
    """Identify visible owner processes for one TCP listening port."""
    _native_report(lambda: extended.port_owner(number), as_json)


def network(
    probe: Annotated[bool, typer.Option("--probe", help="Probe https://www.apple.com/.")] = False,
    allow_network: NetworkOption = False,
    as_json: JsonOption = False,
) -> None:
    """Inspect interfaces, DNS, and routes, optionally probing Apple HTTPS."""

    def report() -> dict[str, object]:
        if probe and not allow_network:
            raise PolicyError(
                "The HTTPS probe contacts www.apple.com; pass --allow-network to consent."
            )
        result = extended.network_report()
        if probe:
            try:
                result["probe"] = extended.probe_network()
            except ToolError as error:
                result["probe"] = {
                    "status": "unavailable",
                    "code": error.code.value,
                    "detail": str(error),
                }
        return result

    _native_report(report, as_json)


def brew(
    outdated: Annotated[
        bool, typer.Option("--outdated", help="Check available package metadata.")
    ] = False,
    allow_network: NetworkOption = False,
    as_json: JsonOption = False,
) -> None:
    """Inspect Homebrew inventory or opt in to outdated checks."""

    def report() -> dict[str, object]:
        if outdated:
            if not allow_network:
                raise PolicyError(
                    "Homebrew may contact its package metadata services; pass --allow-network."
                )
            return extended.outdated()
        result = ToolRegistry().execute(ToolCall(name="homebrew"), RunContext(os_name="Darwin"))
        return dict(result.model_dump(mode="json"))

    _native_report(report, as_json)


def performance(as_json: JsonOption = False) -> None:
    """Report local memory, CPU, and battery observations."""
    _native_report(extended.performance, as_json)


for command in (find, duplicates, organize, reveal, launch, port, network, brew, performance):
    app.command()(command)


def main() -> None:
    args = sys.argv[1:]
    if (
        args
        and not args[0].startswith("-")
        and args[0]
        not in {
            "ask",
            "plan",
            "doctor",
            "diagnose",
            "mutate",
            "undo",
            "history",
            "find",
            "duplicates",
            "organize",
            "reveal",
            "launch",
            "shortcuts",
            "port",
            "network",
            "brew",
            "performance",
        }
    ):
        args.insert(0, "ask")
    app(args=args)
