import json
import re
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from macagent.agent.context import TOOL_TOPICS
from macagent.agent.loop import AgentReport
from macagent.config import Configuration
from macagent.security.paths import PolicyError
from macagent.storage.journal import Journal
from macagent.storage.migrations import version

DEFAULT_RETENTION = 30
PreferenceValue = str | int
PREFERENCE_KEYS = {"provider", "model", "retention_days"}
_TOOL_NAMES = frozenset(TOOL_TOPICS) | {
    "find",
    "duplicates",
    "port",
    "mkdir",
    "move",
    "trash",
    "reveal",
    "terminate",
    "launch",
    "run_shortcut",
}
_STATUSES = {
    "observed",
    "unavailable",
    "proposed",
    "verified",
    "uncertain",
    "partial",
    "ok",
    "conflict",
    "denied",
    "error",
    "cancelled",
    "clarify",
}


def valid_name(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", name):
        raise PolicyError("Use a name of up to 64 letters, digits, underscores, or hyphens.")
    if _looks_like_credential(name):
        raise PolicyError("Credential-like values cannot be saved as names.")
    return name


def _looks_like_credential(value: str) -> bool:
    return bool(
        re.match(r"(?i)(?:sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-|akia[0-9a-z])", value)
        or re.search(r"(?i)(?:^|[-_.])(?:api[_-]?key|password|secret|token)(?:[-_.]|$)", value)
    )


def validate_preference(key: str, value: object) -> PreferenceValue:
    if key == "retention_days":
        if type(value) is int and 1 <= value <= 365:
            return value
    elif (
        key in {"provider", "model"}
        and isinstance(value, str)
        and not _looks_like_credential(value)
    ):
        try:
            Configuration.model_validate({key: value})
        except ValidationError:
            pass
        else:
            return value
    raise PolicyError("Invalid preference. Use provider, model, or retention_days (1 through 365).")


def _preferences(conn: sqlite3.Connection) -> dict[str, PreferenceValue]:
    return {
        key: validate_preference(key, json.loads(value))
        for key, value in conn.execute("SELECT key, value FROM preferences ORDER BY key")
    }


def _cutoff(conn: sqlite3.Connection) -> float:
    days = _preferences(conn).get("retention_days", DEFAULT_RETENTION)
    if not isinstance(days, int):
        raise PolicyError("The stored retention preference is invalid.")
    return time.time() - days * 86400


def _prune(conn: sqlite3.Connection) -> int:
    result = conn.execute("DELETE FROM runs WHERE created_at < ?", (_cutoff(conn),))
    conn.execute(
        "DELETE FROM sessions WHERE NOT EXISTS "
        "(SELECT 1 FROM runs WHERE runs.session=sessions.name)"
    )
    return result.rowcount


def _rows(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor]


class StateStore:
    def __init__(self, home: Path, uid: int) -> None:
        self.journal = Journal(home, uid)

    @contextmanager
    def reader(self) -> Iterator[sqlite3.Connection | None]:
        with self.journal.reader() as conn:
            yield conn if conn is not None and version(conn) >= 1 else None

    def preferences(self) -> dict[str, PreferenceValue]:
        with self.reader() as conn:
            return {} if conn is None else _preferences(conn)

    def set_preference(self, key: str, raw: str) -> PreferenceValue:
        value = validate_preference(
            key, int(raw) if key == "retention_days" and re.fullmatch(r"[0-9]{1,3}", raw) else raw
        )
        with self.journal.writer() as conn, conn:
            if key == "provider" and _preferences(conn).get("provider") != value:
                conn.execute("DELETE FROM preferences WHERE key='model'")
            conn.execute(
                "INSERT INTO preferences VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )
            _prune(conn)
        return value

    def delete_preference(self, key: str) -> bool:
        if key not in PREFERENCE_KEYS:
            raise PolicyError("Unknown preference.")
        with self.reader() as conn:
            if conn is None:
                return False
        with self.journal.writer() as conn, conn:
            count = conn.execute("DELETE FROM preferences WHERE key=?", (key,)).rowcount
            if key == "provider" and count:
                conn.execute("DELETE FROM preferences WHERE key='model'")
            _prune(conn)
            return count > 0

    def context(self, name: str) -> tuple[str, ...]:
        valid_name(name)
        with self.reader() as conn:
            if conn is None:
                return ()
            row = conn.execute(
                "SELECT topics FROM runs WHERE session=? AND created_at>=? "
                "AND status IN ('ok','partial') "
                "AND topics != '[]' ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (name, _cutoff(conn)),
            ).fetchone()
            if row is None:
                return ()
            return tuple(topic for topic in TOOL_TOPICS if topic in json.loads(row[0]))

    def record_session(self, name: str, report: AgentReport) -> None:
        valid_name(name)
        topics = [topic for topic in TOOL_TOPICS if topic in report.topics]
        steps = list(report.tool_runs)
        if not steps:
            steps = [(item.tool, "observed") for item in report.evidence]
            steps += [(tool, "unavailable") for tool in report.unavailable]
            steps += [(tool, "proposed") for tool in report.planned]
        self._record(name, None, report.mode, report.status, topics, steps)

    def record_workflow(self, name: str, status: str, steps: list[tuple[str, str]]) -> None:
        valid_name(name)
        self._record(None, name, "workflow", status, [], steps)

    def _record(
        self,
        session: str | None,
        workflow: str | None,
        mode: str,
        status: str,
        topics: list[str],
        steps: list[tuple[str, str]],
    ) -> None:
        if status not in _STATUSES or any(
            tool not in _TOOL_NAMES or state not in _STATUSES for tool, state in steps
        ):
            raise PolicyError("The run metadata could not be safely recorded.")
        now = time.time()
        run = uuid.uuid4().hex
        with self.journal.writer() as conn, conn:
            if (
                workflow is not None
                and conn.execute("SELECT 1 FROM workflows WHERE name=?", (workflow,)).fetchone()
                is None
            ):
                raise PolicyError("The workflow was deleted before its metadata could be saved.")
            if session is not None:
                conn.execute(
                    "INSERT INTO sessions VALUES (?, ?) "
                    "ON CONFLICT(name) DO UPDATE SET updated_at=excluded.updated_at",
                    (session, now),
                )
            conn.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run, session, workflow, mode, status, json.dumps(topics), now),
            )
            conn.executemany(
                "INSERT INTO tool_runs VALUES (?, ?, ?, ?)",
                [(run, pos, tool, state) for pos, (tool, state) in enumerate(steps)],
            )
            _prune(conn)

    def sessions(self) -> list[dict[str, Any]]:
        with self.reader() as conn:
            if conn is None:
                return []
            return _rows(
                conn,
                "SELECT s.name, MAX(r.created_at) AS updated_at, COUNT(*) AS runs "
                "FROM sessions s JOIN runs r ON r.session=s.name WHERE r.created_at>=? "
                "GROUP BY s.name ORDER BY updated_at DESC LIMIT 100",
                (_cutoff(conn),),
            )

    def session(self, name: str) -> list[dict[str, Any]]:
        valid_name(name)
        with self.reader() as conn:
            if conn is None:
                return []
            runs = _rows(
                conn,
                "SELECT run_id, mode, status, topics, created_at FROM runs "
                "WHERE session=? AND created_at>=? ORDER BY created_at DESC LIMIT 20",
                (name, _cutoff(conn)),
            )
            for run in runs:
                run["topics"] = json.loads(run["topics"])
                run["tools"] = _rows(
                    conn,
                    "SELECT tool,status FROM tool_runs WHERE run_id=? ORDER BY position",
                    (run["run_id"],),
                )
            return runs

    def delete_session(self, name: str) -> bool:
        valid_name(name)
        with self.reader() as conn:
            if conn is None:
                return False
        with self.journal.writer() as conn, conn:
            return conn.execute("DELETE FROM sessions WHERE name=?", (name,)).rowcount > 0

    def save_workflow(self, name: str, definition: str) -> None:
        valid_name(name)
        # Revalidate at persistence as well as at every execution, even for internal callers.
        from macagent.workflows.schema import parse_workflow

        workflow = parse_workflow(definition)
        workflow.validate_scopes(self.journal.directory.parent, self.journal.uid)
        data = workflow.model_dump_json()
        with self.journal.writer() as conn, conn:
            conn.execute(
                "INSERT INTO workflows VALUES (?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                "definition=excluded.definition, updated_at=excluded.updated_at",
                (name, data, time.time()),
            )
            _prune(conn)

    def workflow(self, name: str) -> str:
        valid_name(name)
        with self.reader() as conn:
            row = (
                None
                if conn is None
                else conn.execute(
                    "SELECT definition FROM workflows WHERE name=?", (name,)
                ).fetchone()
            )
            if row is None:
                raise PolicyError("No workflow with that name is saved.")
            return str(row[0])

    def workflows(self) -> list[dict[str, Any]]:
        with self.reader() as conn:
            return (
                []
                if conn is None
                else _rows(conn, "SELECT name, updated_at FROM workflows ORDER BY name LIMIT 100")
            )

    def delete_workflow(self, name: str) -> bool:
        valid_name(name)
        with self.reader() as conn:
            if conn is None:
                return False
        with self.journal.writer() as conn, conn:
            conn.execute("DELETE FROM runs WHERE workflow=?", (name,))
            return conn.execute("DELETE FROM workflows WHERE name=?", (name,)).rowcount > 0

    def export(self, *, include_recovery: bool = False) -> dict[str, object]:
        data: dict[str, object] = {
            "preferences": {},
            "sessions": [],
            "runs": [],
            "tool_runs": [],
            "workflows": [],
            "audit": [],
        }
        if include_recovery:
            data["recovery"] = []
        # The version-zero audit journal is also exportable before any database write.
        with self.journal.reader() as conn:
            if conn is None:
                return data
            conn.execute("BEGIN")
            data["audit"] = _rows(
                conn,
                "SELECT run_id,operation,risk,status,approved_at,finished_at, "
                "detail,undo_of FROM audit",
            )
            if include_recovery:
                recovery = _rows(conn, "SELECT run_id,inverse FROM recovery")
                for row in recovery:
                    row["inverse"] = json.loads(row["inverse"])
                data["recovery"] = recovery
            if version(conn) == 0:
                return data
            cutoff = _cutoff(conn)
            data["preferences"] = _preferences(conn)
            data["sessions"] = _rows(
                conn,
                "SELECT name,updated_at FROM sessions WHERE EXISTS "
                "(SELECT 1 FROM runs WHERE session=sessions.name AND created_at>=?)",
                (cutoff,),
            )
            runs = _rows(conn, "SELECT * FROM runs WHERE created_at>=?", (cutoff,))
            for row in runs:
                row["topics"] = json.loads(row["topics"])
            data["runs"] = runs
            data["tool_runs"] = _rows(
                conn,
                "SELECT t.* FROM tool_runs t JOIN runs r USING(run_id) WHERE r.created_at>=?",
                (cutoff,),
            )
            workflows = _rows(conn, "SELECT * FROM workflows")
            for row in workflows:
                row["definition"] = json.loads(row["definition"])
            data["workflows"] = workflows
        return data

    def prune(self, *, audit: bool = False) -> dict[str, int]:
        with self.journal.reader() as existing:
            if existing is None:
                return {"runs": 0, "audit": 0}
        with self.journal.writer() as conn, conn:
            count = _prune(conn)
            removed = 0
            if audit:
                cutoff = _cutoff(conn)
                conn.execute(
                    "DELETE FROM recovery WHERE run_id IN (SELECT run_id FROM audit "
                    "WHERE finished_at < ? AND status NOT IN ('pending','uncertain') "
                    "AND run_id NOT IN (SELECT undo_of FROM audit WHERE undo_of IS NOT NULL "
                    "AND (finished_at IS NULL OR finished_at>=? "
                    "OR status IN ('pending','uncertain'))))",
                    (cutoff, cutoff),
                )
                removed = conn.execute(
                    "DELETE FROM audit WHERE finished_at < ? "
                    "AND status NOT IN ('pending','uncertain') "
                    "AND run_id NOT IN (SELECT undo_of FROM audit WHERE undo_of IS NOT NULL "
                    "AND (finished_at IS NULL OR finished_at>=? "
                    "OR status IN ('pending','uncertain')))",
                    (cutoff, cutoff),
                ).rowcount
            return {"runs": count, "audit": removed}

    def clear(self, category: str) -> None:
        statements = {
            "sessions": ("DELETE FROM sessions",),
            "preferences": ("DELETE FROM preferences",),
            "workflows": ("DELETE FROM runs WHERE workflow IS NOT NULL", "DELETE FROM workflows"),
            "audit": ("DELETE FROM recovery", "DELETE FROM audit"),
        }
        if category not in statements:
            raise PolicyError("Choose sessions, preferences, workflows, or audit.")
        with self.journal.reader() as existing:
            if existing is None:
                return
        with self.journal.writer() as conn, conn:
            for statement in statements[category]:
                conn.execute(statement)
