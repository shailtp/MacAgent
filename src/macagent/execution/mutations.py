import json
import os
import re
import stat
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from macagent.execution import macos
from macagent.execution.runner import NativeRunner, run_native
from macagent.security.approval import Approval, Challenge
from macagent.security.paths import Entry, Identity, PolicyError, Scope
from macagent.storage.journal import Journal, begin, finish
from macagent.tools import desktop
from macagent.tools.contracts import RiskLevel, ToolError


class Operation(StrEnum):
    MKDIR = "mkdir"
    MOVE = "move"
    TRASH = "trash"
    TERMINATE = "terminate"
    REVEAL = "reveal"
    LAUNCH = "launch"
    RUN_SHORTCUT = "run_shortcut"
    UNDO_MKDIR = "undo_mkdir"
    UNDO_MOVE = "undo_move"
    UNDO_TRASH = "undo_trash"


class Recovery(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    operation: Operation
    root: str
    source: str
    destination: str | None = None
    identity: Identity
    root_identity: tuple[int, int, int, int, int]
    source_parent: tuple[int, int, int, int, int]
    destination_parent: tuple[int, int, int, int, int] | None = None


@dataclass(frozen=True)
class Action:
    operation: Operation
    root: str
    source: str | None = None
    destination: str | None = None
    pid: int | None = None
    undo_of: str | None = None
    recovery: Recovery | None = None


@dataclass(frozen=True)
class Plan:
    action: Action
    risk: RiskLevel
    root_identity: tuple[int, int, int, int, int]
    source_parent: tuple[int, int, int, int, int] | None = None
    destination_parent: tuple[int, int, int, int, int] | None = None
    identity: Identity | None = None
    process: macos.Process | None = None
    native_target: str | None = None
    native_label: str | None = None

    def canonical(self) -> bytes:
        action = self.action
        return json.dumps(
            {
                "operation": action.operation,
                "root": action.root,
                "source": action.source,
                "destination": action.destination,
                "pid": action.pid,
                "undo_of": action.undo_of,
                "risk": self.risk,
                "conditions": self.conditions(),
                "process": asdict(self.process) if self.process else None,
                "native_target": self.native_target,
                "native_label": self.native_label,
                "recovery": action.recovery.model_dump(mode="json") if action.recovery else None,
            },
            sort_keys=True,
            ensure_ascii=True,
        ).encode()

    def conditions(self) -> dict[str, object]:
        return {
            "root_identity": self.root_identity,
            "source_parent": self.source_parent,
            "destination_parent": self.destination_parent,
            "target": asdict(self.identity) if self.identity else None,
            "process_birth": self.process.started if self.process else None,
        }

    def preview(self) -> dict[str, str | int | bool | None]:
        return {
            "operation": self.action.operation,
            "risk": self.risk,
            "root": self.action.root,
            "source": self.action.source,
            "destination": self.action.destination,
            "pid": self.action.pid,
            "executable": self.process.executable if self.process else None,
            "native_target": self.native_target,
            "native_label": self.native_label,
            "undoable": self.action.operation in {Operation.MKDIR, Operation.MOVE, Operation.TRASH},
            "reverses_run": self.action.undo_of,
        }


@dataclass(frozen=True)
class Outcome:
    run_id: str
    status: str
    detail: str


@dataclass(frozen=True)
class Native:
    rename: Callable[[Entry, Entry], None] = macos.rename_exclusive
    trash: Callable[[Path], Path] = macos.move_to_trash
    probe: Callable[[int], macos.Process] = macos.process_info
    signal: Callable[[macos.Process], bool] = macos.terminate
    check_trash: Callable[[], None] = macos.trash_available
    desktop_runner: NativeRunner = run_native
    app_running: Callable[[str], bool] = desktop.app_running


class Mutations:
    def __init__(self, home: Path, os_name: str, *, native: Native | None = None) -> None:
        self.home = home.resolve(strict=True)
        self.os_name = os_name
        self.uid = os.geteuid()
        self.journal = Journal(self.home, self.uid)
        self.native = native or Native()
        self._approval = Approval()
        self._reviewable: Plan | None = None

    def prepare(
        self,
        operation: str,
        root: str,
        target: str,
        destination: str | None = None,
        *,
        origin: str = "cli",
    ) -> Plan:
        self._route(origin)
        if operation not in {"mkdir", "move", "trash", "terminate", "reveal"}:
            raise PolicyError("The requested mutation is outside the allowlist.")
        op = Operation(operation)
        if (destination is not None) != (op == Operation.MOVE):
            raise PolicyError("Exactly one destination is required for move only.")
        scope = Scope(self.home, root, self.uid)
        if op == Operation.TERMINATE:
            if re.fullmatch(r"[1-9][0-9]{0,9}", target) is None or not 2 <= int(target) < 2**31:
                raise PolicyError("Enter one positive, non-system process ID.")
            action = Action(op, str(scope.root), pid=int(target))
        else:
            action = Action(
                op,
                str(scope.root),
                str(scope.target(target)),
                str(scope.target(destination)) if destination is not None else None,
            )
        self._reviewable = self._prepare(action)
        return self._reviewable

    def prepare_desktop(self, operation: str, target: str, *, origin: str = "cli") -> Plan:
        self._route(origin)
        if operation not in {"launch", "run_shortcut"}:
            raise PolicyError("This desktop action is outside the allowlist.")
        if len(target) > 4096:
            raise PolicyError("The selected desktop target is too long.")
        action = Action(Operation(operation), str(self.home), source=target)
        self._reviewable = self._prepare(action)
        return self._reviewable

    def prepare_undo(self, run: str, *, origin: str = "cli") -> Plan:
        self._route(origin)
        if re.fullmatch(r"[0-9a-f]{32}", run) is None:
            raise PolicyError("Enter a valid run identifier from history.")
        with self.journal.reader() as conn:
            row = (
                None
                if conn is None
                else conn.execute(
                    "SELECT r.inverse FROM audit a JOIN recovery r USING(run_id) "
                    "WHERE a.run_id=? AND a.status='verified' AND NOT EXISTS "
                    "(SELECT 1 FROM audit u WHERE u.undo_of=a.run_id "
                    "AND u.status IN ('pending', 'uncertain', 'verified'))",
                    (run,),
                ).fetchone()
            )
        if row is None:
            raise PolicyError("Undo is unavailable for this run or was already attempted.")
        try:
            recovery = Recovery.model_validate_json(row[0])
        except ValidationError:
            raise PolicyError("The saved inverse operation is invalid.") from None
        if recovery.operation not in {
            Operation.UNDO_MKDIR,
            Operation.UNDO_MOVE,
            Operation.UNDO_TRASH,
        }:
            raise PolicyError("The saved inverse operation is outside the allowlist.")
        self._reviewable = self._prepare(
            Action(
                recovery.operation,
                recovery.root,
                recovery.source,
                recovery.destination,
                undo_of=run,
                recovery=recovery,
            )
        )
        return self._reviewable

    def offer(self, plan: Plan, *, interactive: bool, origin: str = "cli") -> Challenge:
        self._route(origin)
        if not interactive:
            raise PolicyError("Mutation approval requires an interactive terminal.")
        if self._reviewable is None or self._reviewable != plan:
            raise PolicyError("The action was not prepared by this approval session.")
        self._reviewable = None
        if plan.action.operation == Operation.TRASH:
            self.native.check_trash()
        return self._approval.offer(plan.canonical())

    def execute(
        self, plan: Plan, response: str, *, interactive: bool, origin: str = "cli"
    ) -> Outcome:
        self._route(origin)
        self._approval.consume(plan.canonical(), response, interactive=interactive)
        if self._prepare(plan.action) != plan:
            raise PolicyError("The target changed after preview. Request a fresh approval.")
        with self.journal.writer() as conn:
            run = begin(
                conn,
                plan.action.operation,
                plan.risk,
                json.dumps(plan.conditions()),
                plan.action.undo_of,
            )
            try:
                with self._inspect(plan.action) as (current, scope, source, destination):
                    if current != plan:
                        raise PolicyError("The target changed after preview.")
                    status, detail, inverse = self._perform(current, scope, source, destination)
            except ToolError:
                status, detail, inverse = (
                    "uncertain",
                    "The native request could not be verified.",
                    None,
                )
            except PolicyError:
                status, detail, inverse = "denied", "Execution preconditions no longer hold.", None
            except OSError as error:
                if macos.conflict(error):
                    status, detail, inverse = (
                        "conflict",
                        "The destination or directory changed.",
                        None,
                    )
                else:
                    status, detail, inverse = (
                        "uncertain",
                        "The native operation could not be verified.",
                        None,
                    )
            finish(conn, run, status, detail, inverse.model_dump(mode="json") if inverse else None)
        return Outcome(run, status, detail)

    def _route(self, origin: str) -> None:
        if origin != "cli" or self.os_name != "Darwin" or self.uid == 0 or os.getuid() != self.uid:
            raise PolicyError(
                "This execution route, operating system, or account is not authorized."
            )

    def _prepare(self, action: Action) -> Plan:
        try:
            with self._inspect(action) as (plan, _, _, _):
                return plan
        except ToolError as error:
            raise PolicyError(str(error)) from None
        except (OSError, ValueError):
            raise PolicyError(
                "Could not safely inspect the target and its parent directories."
            ) from None

    @contextmanager
    def _inspect(
        self, action: Action
    ) -> Iterator[tuple[Plan, Scope | None, Entry | None, Entry | None]]:
        op = action.operation
        if op in {Operation.LAUNCH, Operation.RUN_SHORTCUT}:
            yield self._desktop_plan(action), None, None, None
            return
        scope = Scope(self.home, action.root, self.uid)
        with ExitStack() as stack:
            _, root = stack.enter_context(scope.directory(scope.root))
            root_identity = root.directory_key()
            if op == Operation.TERMINATE:
                process, executable_identity = self._process(action, scope, stack)
                yield Plan(
                    action,
                    RiskLevel.HIGH_RISK,
                    root_identity,
                    identity=executable_identity,
                    process=process,
                ), scope, None, None
                return
            if action.source is None:
                raise PolicyError("The file action needs a target.")
            if op == Operation.UNDO_TRASH:
                target = self._trash_path(Path(action.source))
            else:
                target = scope.target(action.source)
            source = stack.enter_context(scope.parent(target))
            destination = None
            destination_parent = None
            if action.destination is not None:
                destination = stack.enter_context(scope.parent(scope.target(action.destination)))
                if destination.identity() is not None:
                    raise PolicyError("The destination already exists. It will not be replaced.")
                if destination.parent.device != source.parent.device:
                    raise PolicyError("Cross-volume moves are outside the mutation scope.")
            if destination is not None:
                destination_parent = destination.parent.directory_key()
            if op == Operation.TRASH:
                _, trash = stack.enter_context(scope.directory(self.home / ".Trash"))
                if trash.mode & 0o077:
                    raise PolicyError("The local Trash directory must be private.")
                destination_parent = trash.directory_key()
            identity = source.identity()
            if op == Operation.MKDIR:
                if identity is not None:
                    raise PolicyError("The folder target already exists.")
            elif op == Operation.UNDO_MKDIR:
                if identity is None or not stat.S_ISDIR(identity.mode) or identity.uid != self.uid:
                    raise PolicyError("The folder created by this run is unavailable.")
                fd, pinned = stack.enter_context(scope.directory(target))
                with os.scandir(fd) as listing:
                    if pinned != identity or next(listing, None) is not None:
                        raise PolicyError("Undo only removes the original empty folder.")
            else:
                identity = scope.file(source)
            plan = Plan(
                action,
                RiskLevel.HIGH_RISK if op == Operation.REVEAL else RiskLevel.REVERSIBLE,
                root_identity,
                source.parent.directory_key(),
                destination_parent,
                identity,
            )
            if action.recovery is not None:
                self._verify_recovery(plan, action.recovery)
            yield plan, scope, source, destination

    def _desktop_plan(self, action: Action) -> Plan:
        if action.source is None or action.root != str(self.home):
            raise PolicyError("The selected desktop action is invalid.")
        root_identity = Identity.from_stat(self.home.stat()).directory_key()
        if action.operation == Operation.LAUNCH:
            target, identity = desktop.application(action.source)
            return Plan(
                action, RiskLevel.HIGH_RISK, root_identity, identity=identity, native_target=target
            )
        identifier, label = desktop.shortcut(action.source, runner=self.native.desktop_runner)
        return Plan(
            action, RiskLevel.HIGH_RISK, root_identity, native_target=identifier, native_label=label
        )

    def _process(
        self, action: Action, scope: Scope, stack: ExitStack
    ) -> tuple[macos.Process, Identity]:
        if action.pid is None or action.pid in {os.getpid(), os.getppid()}:
            raise PolicyError("The target process is protected.")
        info = self.native.probe(action.pid)
        if (
            info.pid != action.pid
            or info.protected
            or info.group == os.getpgrp()
            or {info.uid, info.real_uid, info.saved_uid} != {self.uid}
            or not info.started[0]
        ):
            raise PolicyError("The process is protected or is not owned by this account.")
        entry = stack.enter_context(scope.parent(scope.target(info.executable)))
        identity = scope.file(entry)
        if not identity.mode & 0o111:
            raise PolicyError(
                "The process executable cannot be verified inside the approved directory."
            )
        return info, identity

    def _trash_path(self, path: Path) -> Path:
        if path.parent != self.home / ".Trash" or path.name in {"", ".", ".."}:
            raise PolicyError("The location is outside the current user's local Trash.")
        return path

    @staticmethod
    def _verify_recovery(plan: Plan, recovery: Recovery) -> None:
        if (
            plan.identity != recovery.identity
            or plan.root_identity != recovery.root_identity
            or plan.source_parent != recovery.source_parent
            or plan.destination_parent != recovery.destination_parent
        ):
            raise PolicyError("The original item or its parent changed. Undo was refused.")

    def _perform(
        self,
        plan: Plan,
        scope: Scope | None,
        source: Entry | None,
        destination: Entry | None,
    ) -> tuple[str, str, Recovery | None]:
        action = plan.action
        op = action.operation
        if op in {Operation.LAUNCH, Operation.RUN_SHORTCUT}:
            if plan.native_target is None or self._desktop_plan(action) != plan:
                raise PolicyError("The desktop target changed before execution.")
            desktop.request_gui(op, plan.native_target, runner=self.native.desktop_runner)
            if op == Operation.RUN_SHORTCUT:
                return (
                    "verified",
                    "Shortcuts reported completion; individual effects were not checked.",
                    None,
                )
            if self.native.app_running(plan.native_target):
                return "verified", "macOS reports the selected application is running.", None
            return (
                "uncertain",
                "macOS accepted the request; resulting effects were not independently verified.",
                None,
            )
        if op == Operation.TERMINATE and plan.process is not None:
            return _verified(self.native.signal(plan.process), None)
        if scope is None or source is None or action.source is None:
            raise PolicyError("No validated mutation target is available.")
        if source.identity() != plan.identity:
            raise PolicyError("The item changed before execution.")
        if op == Operation.REVEAL:
            with scope.parent(Path(action.source)) as named:
                if (
                    named.parent.directory_key() != source.parent.directory_key()
                    or named.identity() != plan.identity
                ):
                    raise PolicyError("The Finder target changed before execution.")
                desktop.request_gui(op, action.source, runner=self.native.desktop_runner)
            return (
                "uncertain",
                "Finder accepted the reveal request; visible selection was not verified.",
                None,
            )
        if op == Operation.MKDIR:
            os.mkdir(source.name, mode=0o700, dir_fd=source.parent_fd)
            created = source.identity()
            if created is None or not stat.S_ISDIR(created.mode) or created.uid != scope.uid:
                return _verified(False, None)
            inverse = Recovery(
                operation=Operation.UNDO_MKDIR,
                root=action.root,
                source=action.source,
                identity=created,
                root_identity=plan.root_identity,
                source_parent=source.parent.directory_key(),
            )
            return _verified(True, inverse)
        if op == Operation.UNDO_MKDIR:
            os.rmdir(source.name, dir_fd=source.parent_fd)
            return _verified(source.identity() is None, None)
        if op == Operation.TRASH:
            return self._trash(plan, scope, source)
        if (
            op in {Operation.MOVE, Operation.UNDO_MOVE, Operation.UNDO_TRASH}
            and destination is not None
        ):
            self.native.rename(source, destination)
            moved = destination.identity()
            valid = moved == plan.identity and moved is not None and source.identity() is None
            move_inverse = None
            if (
                valid
                and op == Operation.MOVE
                and moved is not None
                and action.destination is not None
            ):
                move_inverse = Recovery(
                    operation=Operation.UNDO_MOVE,
                    root=action.root,
                    source=action.destination,
                    destination=action.source,
                    identity=moved,
                    root_identity=plan.root_identity,
                    source_parent=destination.parent.directory_key(),
                    destination_parent=source.parent.directory_key(),
                )
            return _verified(valid, move_inverse)
        raise PolicyError("The requested operation is outside the executor allowlist.")

    def _trash(self, plan: Plan, scope: Scope, source: Entry) -> tuple[str, str, Recovery | None]:
        if plan.action.source is None:
            raise PolicyError("No validated Trash source is available.")
        path = Path(plan.action.source)
        # Foundation resolves a path, so re-open the named parent just before calling it.
        with (
            scope.parent(path) as named,
            scope.directory(self.home / ".Trash") as (_, trash_parent),
        ):
            if (
                named.parent.directory_key() != source.parent.directory_key()
                or named.identity() != plan.identity
                or trash_parent.directory_key() != plan.destination_parent
            ):
                raise PolicyError("The Trash source changed before execution.")
            result = self.native.trash(path)
        try:
            location = self._trash_path(result)
            with scope.parent(location) as entry:
                moved = scope.file(entry)
                valid = moved == plan.identity and source.identity() is None
                inverse = Recovery(
                    operation=Operation.UNDO_TRASH,
                    root=plan.action.root,
                    source=str(location),
                    destination=str(path),
                    identity=moved,
                    root_identity=plan.root_identity,
                    source_parent=entry.parent.directory_key(),
                    destination_parent=source.parent.directory_key(),
                )
                return _verified(valid, inverse if valid else None)
        except (PolicyError, OSError):
            return _verified(False, None)


def _verified(ok: bool, inverse: Recovery | None) -> tuple[str, str, Recovery | None]:
    if ok:
        return "verified", "The resulting state was verified.", inverse
    return "uncertain", "The resulting state could not be verified.", None
