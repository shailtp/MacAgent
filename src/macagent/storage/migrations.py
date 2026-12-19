import sqlite3

from macagent.security.paths import PolicyError

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    run_id TEXT PRIMARY KEY, operation TEXT NOT NULL, risk TEXT NOT NULL,
    status TEXT NOT NULL, approved_at REAL NOT NULL, finished_at REAL,
    preconditions TEXT NOT NULL, detail TEXT, undo_of TEXT REFERENCES audit(run_id)
);
CREATE TABLE IF NOT EXISTS recovery (
    run_id TEXT PRIMARY KEY REFERENCES audit(run_id), inverse TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preferences (
    key TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    name TEXT PRIMARY KEY, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, session TEXT REFERENCES sessions(name) ON DELETE CASCADE,
    workflow TEXT, mode TEXT NOT NULL, status TEXT NOT NULL, topics TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_session_time ON runs(session, created_at DESC);
CREATE TABLE IF NOT EXISTS tool_runs (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    position INTEGER NOT NULL, tool TEXT NOT NULL, status TEXT NOT NULL,
    PRIMARY KEY(run_id, position)
);
CREATE TABLE IF NOT EXISTS workflows (
    name TEXT PRIMARY KEY, definition TEXT NOT NULL, updated_at REAL NOT NULL
);
"""


def version(conn: sqlite3.Connection) -> int:
    number = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if not 0 <= number <= SCHEMA_VERSION:
        raise PolicyError("This database requires a newer MacAgent version.")
    return number


def migrate(conn: sqlite3.Connection) -> None:
    if version(conn) == 0:
        # Version zero includes both a fresh database and the Milestone 3 journal.
        conn.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + "\nPRAGMA user_version=1;\nCOMMIT;")
