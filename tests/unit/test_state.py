import json
import os
import sqlite3
import stat
import time
from pathlib import Path

import pytest

from macagent.agent.context import requested_tools
from macagent.agent.evidence import Evidence
from macagent.agent.loop import AgentReport
from macagent.execution.mutations import Mutations, Outcome, Plan
from macagent.security.paths import PolicyError
from macagent.storage.migrations import SCHEMA_VERSION, version
from macagent.storage.state import StateStore


def _store(tmp_path: Path) -> StateStore:
    return StateStore(tmp_path.resolve(), os.geteuid())


def _approve(engine: Mutations, plan: Plan) -> Outcome:
    challenge = engine.offer(plan, interactive=True)
    return engine.execute(plan, f"approve {challenge.code}", interactive=True)


def test_reading_empty_state_does_not_create_storage(tmp_path: Path) -> None:
    store = _store(tmp_path)
    assert store.preferences() == {} and not store.sessions() and not store.workflows()
    assert store.context("work") == () and store.export()["audit"] == []
    assert not store.journal.directory.exists()


def test_preferences_validate_and_can_be_inspected_deleted(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for key, value in (
        ("api_key", "fixture-sensitive"),
        ("model", "sk-proj-fixture"),
        ("retention_days", "0"),
        ("provider", "unknown"),
    ):
        with pytest.raises(PolicyError):
            store.set_preference(key, value)
    assert not store.journal.directory.exists()
    store.set_preference("provider", "ollama")
    store.set_preference("model", "llama3.2")
    store.set_preference("retention_days", "7")
    assert store.preferences() == {"provider": "ollama", "model": "llama3.2", "retention_days": 7}
    assert stat.S_IMODE(store.journal.directory.stat().st_mode) == 0o700
    assert stat.S_IMODE(store.journal.database.stat().st_mode) == 0o600
    assert store.delete_preference("model")
    assert "model" not in store.preferences()


def test_opt_in_session_saves_metadata_only_and_followups_stay_in_scope(tmp_path: Path) -> None:
    store = _store(tmp_path)
    marker = "fixture-private-observation"
    report = AgentReport(
        mode="ask",
        status="ok",
        answer=marker,
        topics=["disk"],
        evidence=[Evidence(tool="disk", source="fixture", observations=[marker])],
    )
    store.record_session("work", report)
    assert store.context("work") == ("disk",)
    assert store.context("other") == ()
    assert requested_tools("check again", store.context("work")) == ("disk",)
    assert requested_tools("what about memory?", store.context("work")) == (
        "memory",
        "memory_capacity",
    )
    assert requested_tools("unrelated question", store.context("work")) == ()
    export = json.dumps(store.export())
    assert marker not in export and marker.encode() not in store.journal.database.read_bytes()
    records = store.session("work")
    assert records[0]["tools"] == [{"tool": "disk", "status": "observed"}]
    assert store.delete_session("work")
    assert store.export()["tool_runs"] == [] and not store.sessions()


def test_retention_hides_then_prunes_expired_runs(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.set_preference("retention_days", "1")
    store.record_session("expired", AgentReport(mode="ask", topics=["system"]))
    store.save_workflow(
        "task", '{"version":1,"steps":[{"kind":"diagnostic","risk":"read_only","tool":"disk"}]}'
    )
    store.record_workflow("task", "ok", [("disk", "ok")])
    with store.journal.writer() as conn, conn:
        conn.execute("UPDATE runs SET created_at=?", (time.time() - 2 * 86400,))
    assert not store.sessions() and store.context("expired") == () and store.export()["runs"] == []
    assert store.prune() == {"runs": 2, "audit": 0}
    with store.reader() as retained:
        assert retained is not None
        assert retained.execute("SELECT COUNT(*) FROM tool_runs").fetchone() == (0,)
        assert retained.execute("SELECT COUNT(*) FROM sessions").fetchone() == (0,)


def test_migration_preserves_version_zero_undo_records(tmp_path: Path) -> None:
    store = _store(tmp_path)
    home = tmp_path.resolve()
    scope = home / "work"
    scope.mkdir(mode=0o700)
    engine = Mutations(home, "Darwin")
    first = _approve(engine, engine.prepare("mkdir", str(scope), "result"))
    assert first.status == "verified"
    # Recreate the pre-M5 layout while preserving a real, verified mutation and inverse.
    with sqlite3.connect(store.journal.database) as conn:
        conn.execute("DROP TABLE tool_runs")
        conn.execute("DROP TABLE runs")
        conn.execute("DROP TABLE sessions")
        conn.execute("DROP TABLE preferences")
        conn.execute("DROP TABLE workflows")
        conn.execute("PRAGMA user_version=0")
    assert store.preferences() == {} and len(store.export()["audit"]) == 1  # type: ignore[arg-type]
    store.set_preference("retention_days", "14")
    with store.journal.reader() as migrated:
        assert migrated is not None and version(migrated) == SCHEMA_VERSION
    inverse = _approve(engine, engine.prepare_undo(first.run_id))
    assert inverse.status == "verified" and not (scope / "result").exists()


def test_audit_retention_is_explicit_and_preserves_recent_undo_links(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.set_preference("retention_days", "1")
    home = tmp_path.resolve()
    root = home / "work"
    root.mkdir(mode=0o700)
    engine = Mutations(home, "Darwin")
    first = _approve(engine, engine.prepare("mkdir", str(root), "one"))
    undo = _approve(engine, engine.prepare_undo(first.run_id))
    with store.journal.writer() as conn, conn:
        conn.execute(
            "UPDATE audit SET finished_at=? WHERE run_id=?", (time.time() - 2 * 86400, first.run_id)
        )
    assert store.prune() == {"runs": 0, "audit": 0}
    assert store.prune(audit=True)["audit"] == 0
    with store.journal.writer() as conn, conn:
        conn.execute(
            "UPDATE audit SET finished_at=? WHERE run_id=?", (time.time() - 2 * 86400, undo.run_id)
        )
    assert store.prune(audit=True)["audit"] == 2
    assert store.journal.history() == []


def test_future_schema_and_insecure_store_are_denied(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.set_preference("provider", "ollama")
    with sqlite3.connect(store.journal.database) as conn:
        conn.execute("PRAGMA user_version=99")
    with pytest.raises(PolicyError, match="newer"):
        store.preferences()
    store.journal.directory.chmod(0o755)
    with pytest.raises(PolicyError, match="private"):
        store.preferences()


def test_audit_export_private_recovery_is_opt_in_and_clear_removes_undo(tmp_path: Path) -> None:
    store = _store(tmp_path)
    home = tmp_path.resolve()
    root = home / "work"
    root.mkdir(mode=0o700)
    engine = Mutations(home, "Darwin")
    made = _approve(engine, engine.prepare("mkdir", str(root), "private-fixture-path"))
    assert made.status == "verified"
    assert "private-fixture-path" not in json.dumps(store.export())
    assert "private-fixture-path" in json.dumps(store.export(include_recovery=True))
    store.clear("audit")
    assert store.journal.history() == [] and (root / "private-fixture-path").is_dir()
    with pytest.raises(PolicyError, match="unavailable"):
        engine.prepare_undo(made.run_id)
