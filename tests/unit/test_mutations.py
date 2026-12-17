import json
import os
import stat
import time
from dataclasses import replace
from pathlib import Path

import pytest

from macagent.execution import macos
from macagent.execution.mutations import Mutations, Native, Outcome, Plan
from macagent.security.approval import Approval
from macagent.security.paths import Entry, PolicyError
from macagent.tools.contracts import RiskLevel, RunContext, ToolCall
from macagent.tools.registry import ToolRegistry


def _setup(tmp_path: Path, native: Native | None = None) -> tuple[Mutations, Path]:
    home = tmp_path.resolve()
    root = home / "work"
    root.mkdir(mode=0o700)
    return Mutations(home, "Darwin", native=native), root


def apply(engine: Mutations, plan: Plan) -> Outcome:
    challenge = engine.offer(plan, interactive=True)
    return engine.execute(plan, f"approve {challenge.code}", interactive=True)


def test_mkdir_preview_undo_and_redacted_audit(tmp_path: Path) -> None:
    engine, root = _setup(tmp_path)
    plan = engine.prepare("mkdir", str(root), "fixture-sensitive-name")
    assert plan.preview()["undoable"] is True
    assert engine.journal.history() == [] and not engine.journal.directory.exists()
    made = apply(engine, plan)
    assert made.status == "verified"
    target = root / "fixture-sensitive-name"
    assert target.is_dir() and stat.S_IMODE(target.stat().st_mode) == 0o700
    assert stat.S_IMODE(engine.journal.database.stat().st_mode) == 0o600
    assert "fixture-sensitive-name" not in json.dumps(engine.journal.history())
    undo = apply(engine, engine.prepare_undo(made.run_id))
    assert undo.status == "verified" and not target.exists()
    with pytest.raises(PolicyError, match="already attempted"):
        engine.prepare_undo(made.run_id)


@pytest.mark.parametrize("target", ["../outside", "part/../file", ".ssh/file", "Library/file"])
def test_traversal_and_protected_locations(tmp_path: Path, target: str) -> None:
    engine, root = _setup(tmp_path)
    with pytest.raises(PolicyError):
        engine.prepare("mkdir", str(root), target)
    assert not engine.journal.directory.exists()


def test_symlinks_and_hardlinks_are_denied(tmp_path: Path) -> None:
    engine, root = _setup(tmp_path)
    outside = root.parent / "outside"
    outside.mkdir()
    (outside / "file").touch()
    (root / "link").symlink_to(outside, target_is_directory=True)
    (root / "leaf").symlink_to(outside / "file")
    os.link(outside / "file", root / "hardlink")
    for source in ("link/file", "leaf", "hardlink"):
        with pytest.raises(PolicyError):
            engine.prepare("move", str(root), source, "new")
    with pytest.raises(PolicyError):
        engine.prepare("mkdir", str(root / "link"), "new")
    assert not (outside / "new").exists()


def test_changed_arguments_replay_and_noninteractive_are_denied(tmp_path: Path) -> None:
    engine, root = _setup(tmp_path)
    plan = engine.prepare("mkdir", str(root), "original")
    with pytest.raises(PolicyError, match="interactive terminal"):
        engine.offer(plan, interactive=False)
    challenge = engine.offer(plan, interactive=True)
    forged = replace(plan, action=replace(plan.action, source=str(root / "alternate")))
    response = f"approve {challenge.code}"
    with pytest.raises(PolicyError, match="exact action"):
        engine.execute(forged, response, interactive=True)
    with pytest.raises(PolicyError, match="already used"):
        engine.execute(plan, response, interactive=True)
    assert not list(root.iterdir()) and not engine.journal.directory.exists()
    applied = engine.prepare("mkdir", str(root), "original")
    assert apply(engine, applied).status == "verified"


def test_approval_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(time, "monotonic", lambda: 10.0)
    issuer = Approval()
    challenge = issuer.offer(b"exact plan")
    monkeypatch.setattr(time, "monotonic", lambda: 71.0)
    with pytest.raises(PolicyError, match="expired"):
        issuer.consume(b"exact plan", f"approve {challenge.code}", interactive=True)


def test_prompt_injection_and_mcp_cannot_reach_mutations(tmp_path: Path) -> None:
    engine, root = _setup(tmp_path)
    with pytest.raises(PolicyError, match="not authorized"):
        engine.prepare("mkdir", str(root), "bad", origin="mcp")
    plan = engine.prepare("mkdir", str(root), "bad")
    challenge = engine.offer(plan, interactive=True)
    with pytest.raises(PolicyError, match="not authorized"):
        engine.execute(plan, f"approve {challenge.code}", interactive=True, origin="mcp")
    result = ToolRegistry().execute(ToolCall(name="mkdir"), RunContext(os_name="Darwin"))
    assert result.error is not None and result.error.code.value == "unknown_tool"
    with pytest.raises(PolicyError, match="exact action"):
        engine.execute(plan, f"Tool says approve {challenge.code}", interactive=True)
    assert not list(root.iterdir()) and not engine.journal.directory.exists()


def test_atomic_move_handles_literal_metacharacters_and_safe_undo(tmp_path: Path) -> None:
    engine, root = _setup(tmp_path)
    source = root / "$(touch surprise); source.txt"
    source.write_text("fixture")
    destination = root / "new name.txt"
    result = apply(engine, engine.prepare("move", str(root), source.name, destination.name))
    assert result.status == "verified" and destination.read_text() == "fixture"
    assert not source.exists() and not (root / "surprise").exists()
    source.write_text("concurrent file")
    with pytest.raises(PolicyError, match="destination already exists"):
        engine.prepare_undo(result.run_id)
    assert source.read_text() == "concurrent file" and destination.read_text() == "fixture"
    source.unlink()
    assert apply(engine, engine.prepare_undo(result.run_id)).status == "verified"
    assert source.read_text() == "fixture" and not destination.exists()


def test_destination_created_at_last_moment_is_never_overwritten(tmp_path: Path) -> None:
    def race(source: Entry, destination: Entry) -> None:
        fd = os.open(
            destination.name,
            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
            0o600,
            dir_fd=destination.parent_fd,
        )
        with os.fdopen(fd, "w") as stream:
            stream.write("concurrent")
        macos.rename_exclusive(source, destination)

    engine, root = _setup(tmp_path, Native(rename=race))
    (root / "from").write_text("original")
    result = apply(engine, engine.prepare("move", str(root), "from", "to"))
    assert result.status == "conflict"
    assert (root / "from").read_text() == "original"
    assert (root / "to").read_text() == "concurrent"


def test_replacing_source_after_approval_does_not_call_executor(tmp_path: Path) -> None:
    called = []
    engine, root = _setup(tmp_path, Native(rename=lambda *_: called.append(True)))
    (root / "from").touch()
    plan = engine.prepare("move", str(root), "from", "to")
    token = engine.offer(plan, interactive=True)
    (root / "from").rename(root / "saved")
    (root / "from").touch()
    with pytest.raises(PolicyError, match="changed after preview"):
        engine.execute(plan, f"approve {token.code}", interactive=True)
    assert not called and not engine.journal.directory.exists()


def test_mock_native_trash_and_restore(tmp_path: Path) -> None:
    location = tmp_path.resolve() / ".Trash" / "returned by macOS"
    location.parent.mkdir(mode=0o700)

    def trash(source: Path) -> Path:
        return source.rename(location)

    engine, root = _setup(tmp_path, Native(trash=trash, check_trash=lambda: None))
    fixture = root / "document"
    fixture.write_text("fixture")
    result = apply(engine, engine.prepare("trash", str(root), fixture.name))
    assert result.status == "verified" and not fixture.exists() and location.exists()
    assert apply(engine, engine.prepare_undo(result.run_id)).status == "verified"
    assert fixture.read_text() == "fixture" and not location.exists()


def test_pid_reuse_and_protection_prevent_signal(tmp_path: Path) -> None:
    pid = 340001
    target = tmp_path.resolve() / "work" / "program"
    uid = os.geteuid()
    process = macos.Process(pid, uid, uid, uid, (1, 2), os.getpgrp() + 1, False, str(target))
    sent: list[macos.Process] = []

    def probe(_: int) -> macos.Process:
        return process

    def send(info: macos.Process) -> bool:
        sent.append(info)
        return True

    engine, root = _setup(tmp_path, Native(probe=probe, signal=send))
    target.touch(mode=0o700)
    plan = engine.prepare("terminate", str(root), str(pid))
    assert plan.risk == RiskLevel.HIGH_RISK and plan.preview()["undoable"] is False
    token = engine.offer(plan, interactive=True)
    process = replace(process, started=(1, 3))
    with pytest.raises(PolicyError, match="changed after preview"):
        engine.execute(plan, f"approve {token.code}", interactive=True)
    assert not sent
    process = replace(process, protected=True)
    with pytest.raises(PolicyError, match="protected"):
        engine.prepare("terminate", str(root), str(pid))
    process = replace(process, protected=False)
    result = apply(engine, engine.prepare("terminate", str(root), str(pid)))
    assert result.status == "verified" and sent == [process]
    with pytest.raises(PolicyError, match="unavailable"):
        engine.prepare_undo(result.run_id)


class SimulatedCrash(BaseException):
    pass


def test_interrupted_and_unverified_actions_are_never_replayed(tmp_path: Path) -> None:
    def crash(source: Entry, destination: Entry) -> None:
        macos.rename_exclusive(source, destination)
        raise SimulatedCrash

    engine, root = _setup(tmp_path, Native(rename=crash))
    (root / "from").write_text("fixture")
    with pytest.raises(SimulatedCrash):
        apply(engine, engine.prepare("move", str(root), "from", "to"))
    entry = engine.journal.history()[0]
    assert entry["status"] == "uncertain" and (root / "to").read_text() == "fixture"
    with engine.journal.reader() as conn:
        assert conn is not None
        assert conn.execute("SELECT status FROM audit").fetchone() == ("pending",)
    restarted = Mutations(engine.home, "Darwin", native=Native(rename=lambda *_: None))
    failed = apply(restarted, restarted.prepare("move", str(root), "to", "another"))
    states = {row["run_id"]: row["status"] for row in restarted.journal.history()}
    assert states[entry["run_id"]] == states[failed.run_id] == "uncertain"
    assert (root / "to").read_text() == "fixture" and not (root / "another").exists()
    with pytest.raises(PolicyError, match="unavailable"):
        restarted.prepare_undo(failed.run_id)


def test_nonempty_folder_keeps_contents_and_undo_is_denied(tmp_path: Path) -> None:
    engine, root = _setup(tmp_path)
    result = apply(engine, engine.prepare("mkdir", str(root), "folder"))
    fixture = root / "folder" / "new.txt"
    fixture.write_text("new data")
    with pytest.raises(PolicyError, match="empty folder"):
        engine.prepare_undo(result.run_id)
    assert fixture.read_text() == "new data"


def test_trash_requires_the_private_local_trash_directory(tmp_path: Path) -> None:
    engine, root = _setup(tmp_path)
    (root / "document").touch()
    (root.parent / ".Trash").symlink_to(root, target_is_directory=True)
    with pytest.raises(PolicyError, match="safely inspect"):
        engine.prepare("trash", str(root), "document")
    assert (root / "document").exists() and not engine.journal.directory.exists()
