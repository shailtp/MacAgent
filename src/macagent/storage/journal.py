import fcntl
import json
import os
import sqlite3
import stat
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from macagent.security.paths import PolicyError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    run_id TEXT PRIMARY KEY, operation TEXT NOT NULL, risk TEXT NOT NULL,
    status TEXT NOT NULL, approved_at REAL NOT NULL, finished_at REAL,
    preconditions TEXT NOT NULL, detail TEXT, undo_of TEXT REFERENCES audit(run_id)
);
CREATE TABLE IF NOT EXISTS recovery (
    run_id TEXT PRIMARY KEY REFERENCES audit(run_id), inverse TEXT NOT NULL
);
"""


class Journal:
    def __init__(self, home: Path, uid: int) -> None:
        self.directory = home / ".macagent"
        self.database = self.directory / "journal.sqlite3"
        self.uid = uid

    def _open(self, path: Path, *, create: bool, directory: bool = False) -> int:
        flags = os.O_NOFOLLOW | os.O_CLOEXEC
        flags |= os.O_DIRECTORY if directory else os.O_RDWR if create else os.O_RDONLY
        if create and not directory:
            flags |= os.O_CREAT
        fd = os.open(path, flags, 0o600)
        value = os.fstat(fd)
        private = (
            stat.S_ISDIR(value.st_mode)
            if directory
            else stat.S_ISREG(value.st_mode) and value.st_nlink == 1
        )
        if not private or value.st_uid != self.uid or value.st_mode & 0o077:
            os.close(fd)
            raise PolicyError("The journal is not a private, user-owned store.")
        return fd

    @contextmanager
    def writer(self) -> Iterator[sqlite3.Connection]:
        self.directory.mkdir(mode=0o700, exist_ok=True)
        os.close(self._open(self.directory, create=False, directory=True))
        lock = self._open(self.directory / "journal.lock", create=True)
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise PolicyError("Another approved operation is in progress.") from None
            os.close(self._open(self.database, create=True))
            conn = sqlite3.connect(self.database, timeout=1)
            try:
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA synchronous = FULL")
                conn.executescript(_SCHEMA)
                with conn:
                    conn.execute(
                        "UPDATE audit SET status='uncertain', finished_at=?, detail=? "
                        "WHERE status='pending'",
                        (time.time(), "The previous run was interrupted before verification."),
                    )
                yield conn
            finally:
                conn.close()
        finally:
            os.close(lock)

    @contextmanager
    def reader(self) -> Iterator[sqlite3.Connection | None]:
        try:
            os.close(self._open(self.directory, create=False, directory=True))
            os.close(self._open(self.database, create=False))
        except FileNotFoundError:
            yield None
            return
        conn = sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            yield conn
        finally:
            conn.close()

    def history(self) -> list[dict[str, Any]]:
        with self.reader() as conn:
            if conn is None:
                return []
            lock = self._open(self.directory / "journal.lock", create=False)
            try:
                idle = True
                try:
                    fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    idle = False
                conn.row_factory = sqlite3.Row
                rows = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT run_id, operation, risk, status, approved_at, finished_at, "
                        "detail, undo_of "
                        "FROM audit ORDER BY approved_at DESC LIMIT 100"
                    )
                ]
                for row in rows:
                    if idle and row["status"] == "pending":
                        row["status"] = "uncertain"
                        row["detail"] = "The previous run was interrupted before verification."
                return rows
            finally:
                os.close(lock)


def begin(
    conn: sqlite3.Connection, op: str, risk: str, conditions: str, undo_of: str | None
) -> str:
    run = uuid.uuid4().hex
    with conn:
        if undo_of is not None:
            found = conn.execute(
                "SELECT a.run_id FROM audit a JOIN recovery r USING(run_id) "
                "WHERE a.run_id=? AND a.status='verified' AND NOT EXISTS "
                "(SELECT 1 FROM audit u WHERE u.undo_of=a.run_id "
                "AND u.status IN ('pending', 'uncertain', 'verified'))",
                (undo_of,),
            ).fetchone()
            if found is None:
                raise PolicyError("Undo is unavailable for this run or was already attempted.")
        conn.execute(
            "INSERT INTO audit (run_id, operation, risk, status, approved_at, "
            "preconditions, undo_of) "
            "VALUES (?, ?, ?, 'pending', ?, ?, ?)",
            (run, op, risk, time.time(), conditions, undo_of),
        )
    return run


def finish(
    conn: sqlite3.Connection, run: str, status: str, detail: str, inverse: dict[str, Any] | None
) -> None:
    with conn:
        conn.execute(
            "UPDATE audit SET status=?, finished_at=?, detail=? WHERE run_id=?",
            (status, time.time(), detail, run),
        )
        if status == "verified" and inverse is not None:
            conn.execute("INSERT INTO recovery VALUES (?, ?)", (run, json.dumps(inverse)))
