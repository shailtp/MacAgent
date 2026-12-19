import asyncio
import json
import os
import platform
import sqlite3
import sys
from collections.abc import Callable
from contextvars import ContextVar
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
from macagent.security.approval import Approval
from macagent.security.paths import PolicyError, Scope, account_home
from macagent.shell.zsh import SCRIPT
from macagent.storage.journal import Journal
from macagent.storage.state import DEFAULT_RETENTION, StateStore, valid_name
from macagent.tools import desktop, discovery, extended, organizer
from macagent.tools.contracts import RunContext, ToolCall, ToolError, ToolIssue, ToolResult
from macagent.tools.registry import ToolRegistry
from macagent.workflows.runner import preview as workflow_preview
from macagent.workflows.runner import run_workflow
from macagent.workflows.schema import ScopedStep, load_workflow_file, parse_workflow

app = typer.Typer(no_args_is_help=True, add_completion=False)
JsonOption = Annotated[bool, typer.Option("--json", help="Output a machine-readable report.")]
_no_color: ContextVar[bool] = ContextVar("no_color", default=False)


def _settings(
    no_color: Annotated[bool, typer.Option("--no-color", help="Disable terminal colors.")] = False
) -> None:
    _no_color.set(no_color)


app.callback()(_settings)


def _console(*, stderr: bool = False) -> Console:
    return Console(
        stderr=stderr,
        no_color=True if _no_color.get() else None,
        force_terminal=False if _no_color.get() else None,
    )


def _store() -> StateStore:
    return StateStore(account_home(), os.geteuid())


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
        console = _console()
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
    session: str | None = None,
) -> None:
    store: StateStore | None = None
    record = False
    try:
        saved = load_config()
        store = _store()
        preferences = store.preferences()
        configured_provider = preferences.get("provider", saved.provider)
        configured_model = preferences.get(
            "model", saved.model if configured_provider == saved.provider else None
        )
        selection = provider if provider is not None else configured_provider
        override = (
            model
            if model is not None
            else configured_model if selection == configured_provider else None
        )
        previous: tuple[str, ...] = ()
        if session is not None:
            valid_name(session)
            previous = store.context(session)
            record = True
        chosen = Configuration.model_validate({"provider": selection, "model": override})
        key = credential(chosen.provider, local_only, allow_cloud)
        adapter = HTTPProvider(
            chosen.provider, chosen.model or DEFAULT_MODELS[chosen.provider], key
        )
        console = _console(stderr=True)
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
                previous_topics=previous,
            )
        )
    except ValidationError:
        report = AgentReport(mode=mode, status="error", issue="Invalid provider or model option.")
    except ConfigError as error:
        report = AgentReport(mode=mode, status="error", issue=str(error))
    except (PolicyError, OSError, sqlite3.Error, ValueError):
        report = AgentReport(
            mode=mode, status="error", issue="Local preferences or session could not be read."
        )
    except KeyboardInterrupt:
        report = AgentReport(mode=mode, status="cancelled", issue="Diagnostic run cancelled.")
    if record and session is not None and store is not None:
        try:
            store.record_session(session, report)
        except (PolicyError, OSError, sqlite3.Error):
            if report.status == "ok":
                report.status = "partial"
            report.issue = "The requested session metadata could not be saved."
    if as_json:
        typer.echo(report.model_dump_json())
    else:
        output = _console()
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
SessionOption = Annotated[
    str | None, typer.Option("--session", help="Opt in to a named local session.")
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
    session: SessionOption = None,
) -> None:
    """Answer a diagnostic question using local evidence."""
    _agent_command(
        query,
        "plan" if dry_run else "ask",
        as_json,
        provider,
        model,
        local_only,
        allow_cloud,
        session,
    )


def plan(
    query: str,
    as_json: JsonOption = False,
    provider: ProviderOption = None,
    model: ModelOption = None,
    local_only: LocalOption = False,
    allow_cloud: CloudOption = False,
    session: SessionOption = None,
) -> None:
    """Propose diagnostic checks without running them."""
    _agent_command(query, "plan", as_json, provider, model, local_only, allow_cloud, session)


app.command()(ask)
app.command()(plan)


DryRunOption = Annotated[bool, typer.Option("--dry-run", help="Preview without executing.")]


def _show_mutation(data: dict[str, object], as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=True))
    else:
        console = _console()
        for key, value in data.items():
            if value is not None:
                console.print(Text(f"{key}: {json.dumps(value, ensure_ascii=True)}"))


def _review(mutations: Mutations, plan: Plan, dry_run: bool, as_json: bool) -> None:
    preview: dict[str, object] = dict(plan.preview())
    if dry_run:
        _show_mutation(preview, as_json)
        return
    result = _approve_plan(mutations, plan)
    _show_mutation(
        {"run_id": result.run_id, "status": result.status, "detail": result.detail}, as_json
    )
    if result.status != "verified":
        raise typer.Exit(1)


def _approve_plan(mutations: Mutations, plan: Plan) -> Outcome:
    preview = plan.preview()
    interactive = sys.stdin.isatty() and sys.stderr.isatty()
    challenge = mutations.offer(plan, interactive=interactive)
    console = _console(stderr=True)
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
    return mutations.execute(plan, response, interactive=interactive)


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
            _console().print(Text(json.dumps(report, indent=2, ensure_ascii=False)))
    except ToolError as error:
        _show_mutation(
            {"status": "unavailable", "code": error.code.value, "detail": str(error)}, as_json
        )
        raise typer.Exit(1) from None
    except (PolicyError, OSError, sqlite3.Error, ValueError) as error:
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


config_app = typer.Typer(no_args_is_help=True)
session_app = typer.Typer(no_args_is_help=True)
workflow_app = typer.Typer(no_args_is_help=True)
data_app = typer.Typer(no_args_is_help=True)
shell_app = typer.Typer(no_args_is_help=True)


def config_list(as_json: JsonOption = False) -> None:
    """Inspect explicitly saved preferences."""

    def report() -> dict[str, object]:
        saved = _store().preferences()
        return {"saved": saved, "retention_days": saved.get("retention_days", DEFAULT_RETENTION)}

    _native_report(report, as_json)


def config_set(key: str, value: str, as_json: JsonOption = False) -> None:
    """Save one provider, model, or retention_days preference."""
    _native_report(lambda: {"key": key, "value": _store().set_preference(key, value)}, as_json)


def config_delete(key: str, as_json: JsonOption = False) -> None:
    """Delete one saved preference."""
    _native_report(lambda: {"deleted": _store().delete_preference(key)}, as_json)


def session_list(as_json: JsonOption = False) -> None:
    """List opt-in sessions within the retention window."""
    _native_report(lambda: {"sessions": _store().sessions()}, as_json)


def session_show(name: str, as_json: JsonOption = False) -> None:
    """Inspect the latest redacted run metadata for a session."""
    _native_report(lambda: {"runs": _store().session(name)}, as_json)


def session_delete(name: str, as_json: JsonOption = False) -> None:
    """Delete a named session and its tool metadata."""
    _native_report(lambda: {"deleted": _store().delete_session(name)}, as_json)


def workflow_list(as_json: JsonOption = False) -> None:
    """List saved workflows."""
    _native_report(lambda: {"workflows": _store().workflows()}, as_json)


def workflow_save(name: str, file: Path, as_json: JsonOption = False) -> None:
    """Save a validated versioned JSON workflow."""

    def report() -> dict[str, object]:
        definition = load_workflow_file(file, os.geteuid())
        _store().save_workflow(name, definition.model_dump_json())
        return {"saved": name, "steps": len(definition.steps)}

    _native_report(report, as_json)


def workflow_show(name: str, as_json: JsonOption = False) -> None:
    """Review the declared steps and risks of a saved workflow."""
    _native_report(
        lambda: workflow_preview(
            parse_workflow(_store().workflow(name)), account_home(), os.geteuid()
        ),
        as_json,
    )


def workflow_delete(name: str, as_json: JsonOption = False) -> None:
    """Delete a saved workflow and its run metadata."""
    _native_report(lambda: {"deleted": _store().delete_workflow(name)}, as_json)


def _confirm_read(step: ScopedStep) -> None:
    interactive = sys.stdin.isatty() and sys.stderr.isatty()
    if not interactive:
        raise PolicyError("Sensitive workflow reads require interactive approval.")
    canonical = step.model_dump_json().encode()
    approval = Approval()
    challenge = approval.offer(canonical)
    output = _console(stderr=True)
    output.print(Text(json.dumps(step.model_dump(mode="json"), ensure_ascii=True, indent=2)))
    output.print(Text(f"Type approve {challenge.code} within 60 seconds to read this scope."))
    approval.consume(canonical, sys.stdin.readline(128).rstrip("\r\n"), interactive=interactive)


def workflow_run(name: str, dry_run: DryRunOption = False, as_json: JsonOption = False) -> None:
    """Preview or execute a workflow, stopping on the first failed step."""
    try:
        store = _store()
        definition = parse_workflow(store.workflow(name))
        engine = Mutations(account_home(), diagnostics.host_os())
        if dry_run:
            _show_mutation(workflow_preview(definition, engine.home, engine.uid), as_json)
            return
        console = _console(stderr=True)
        result = run_workflow(
            definition,
            ToolRegistry(),
            engine,
            _approve_plan,
            _confirm_read,
            interactive=sys.stdin.isatty() and sys.stderr.isatty(),
            progress=None if as_json else lambda value: console.print(Text(value, style="dim")),
        )
        try:
            store.record_workflow(
                name, result.status, [(step.tool, step.status) for step in result.steps]
            )
        except (PolicyError, OSError, sqlite3.Error):
            result.status = "error"
            output = {
                **result.model_dump(mode="json"),
                "issue": "Workflow metadata could not be saved.",
            }
            _show_mutation(output, as_json)
            raise typer.Exit(1) from None
        _show_mutation(dict(result.model_dump(mode="json")), as_json)
        if result.status == "cancelled":
            raise typer.Exit(130)
        if result.status != "ok":
            raise typer.Exit(1)
    except (PolicyError, OSError, sqlite3.Error) as error:
        _mutation_error(error, as_json)


def _confirm_data_change(action: str) -> None:
    interactive = sys.stdin.isatty() and sys.stderr.isatty()
    if not interactive:
        raise PolicyError(
            "Removing audit records or clearing a data category requires an interactive terminal."
        )
    approval = Approval()
    challenge = approval.offer(action.encode())
    console = _console(stderr=True)
    console.print(Text(action))
    console.print(
        Text(f"Type approve {challenge.code} within 60 seconds to confirm permanent removal.")
    )
    approval.consume(
        action.encode(), sys.stdin.readline(128).rstrip("\r\n"), interactive=interactive
    )


def data_export(
    include_recovery: Annotated[
        bool, typer.Option("--include-recovery", help="Include private inverse paths.")
    ] = False,
    as_json: JsonOption = False,
) -> None:
    """Export active local metadata and the redacted mutation audit."""
    _native_report(lambda: _store().export(include_recovery=include_recovery), as_json)


def data_prune(
    audit: Annotated[
        bool, typer.Option("--audit", help="Also expire eligible undo records.")
    ] = False,
    as_json: JsonOption = False,
) -> None:
    """Apply the configured retention period."""

    def report() -> dict[str, object]:
        if audit:
            _confirm_data_change(
                "Permanently remove expired eligible audit records and their undo metadata."
            )
        return dict(_store().prune(audit=audit))

    _native_report(report, as_json)


def data_clear(category: str, as_json: JsonOption = False) -> None:
    """Clear sessions, preferences, workflows, or audit records after approval."""

    def report() -> dict[str, object]:
        if category not in {"sessions", "preferences", "workflows", "audit"}:
            raise PolicyError("Choose sessions, preferences, workflows, or audit.")
        _confirm_data_change(f"Permanently clear local {category} records.")
        _store().clear(category)
        return {"cleared": category}

    _native_report(report, as_json)


def shell_init(shell: str) -> None:
    """Print optional Zsh integration for review and sourcing."""
    if shell != "zsh":
        typer.echo("Only zsh integration is supported.", err=True)
        raise typer.Exit(1)
    typer.echo(SCRIPT, nl=False)


config_app.command("list")(config_list)
config_app.command("set")(config_set)
config_app.command("delete")(config_delete)
session_app.command("list")(session_list)
session_app.command("show")(session_show)
session_app.command("delete")(session_delete)
workflow_app.command("list")(workflow_list)
workflow_app.command("save")(workflow_save)
workflow_app.command("show")(workflow_show)
workflow_app.command("delete")(workflow_delete)
workflow_app.command("run")(workflow_run)
data_app.command("export")(data_export)
data_app.command("prune")(data_prune)
data_app.command("clear")(data_clear)
shell_app.command("init")(shell_init)
app.add_typer(config_app, name="config")
app.add_typer(session_app, name="session")
app.add_typer(workflow_app, name="workflow")
app.add_typer(data_app, name="data")
app.add_typer(shell_app, name="shell")


def main() -> None:
    args = sys.argv[1:]
    first = 1 if args and args[0] == "--no-color" else 0
    if first:
        os.environ["NO_COLOR"] = "1"
    if (
        len(args) > first
        and not args[first].startswith("-")
        and args[first]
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
            "config",
            "session",
            "workflow",
            "data",
            "shell",
        }
    ):
        args.insert(first, "ask")
    app(args=args)
