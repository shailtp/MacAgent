import os
import stat
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from macagent.execution.mutations import Mutations, Native, Plan
from macagent.security.paths import Identity, PolicyError, Scope
from macagent.tools import desktop, discovery, extended, organizer
from macagent.tools.contracts import ErrorCode, RunContext, ToolError, ToolSpec


class Runner:
    def __init__(self, outputs: dict[tuple[str, ...], str | ToolError]) -> None:
        self.outputs = outputs
        self.calls: list[tuple[str, ...]] = []

    def __call__(
        self,
        argv: tuple[str, ...],
        spec: ToolSpec,
        context: RunContext,
        *,
        allow_empty_exit_one: bool = False,
    ) -> str:
        assert argv[0] in spec.executables and context.os_name == "Darwin"
        self.calls.append(argv)
        reply = self.outputs[argv]
        if isinstance(reply, ToolError):
            raise reply
        return reply


@pytest.fixture
def scope(tmp_path: Path) -> Scope:
    home = tmp_path.resolve()
    root = home / "Downloads"
    root.mkdir(mode=0o700)
    return Scope(home, str(root), os.geteuid())


def test_spotlight_safe_query_scope_and_missing_index(scope: Scope) -> None:
    expected = scope.root / "Screenshot é 01.png"
    expected.write_bytes(b"fixture")
    outside = scope.home / "Screenshot outside.png"
    outside.touch()
    (scope.root / "Screenshot alias.png").symlink_to(outside)
    (scope.root / "Screenshot cloud.icloud").touch()
    argv = ("/usr/bin/mdfind", "-0", "-onlyin", str(scope.root), "-name", "Screenshot")
    runner = Runner({argv: f"{outside}\0{expected}\0{scope.root / 'Screenshot alias.png'}\0"})
    assert discovery.search(scope, "Screenshot", runner=runner)["matches"] == [str(expected)]
    runner.outputs[argv] = ToolError(ErrorCode.PERMISSION_DENIED, "macOS denied access.")
    report = discovery.search(scope, "Screenshot", runner=runner)
    assert report["matches"] == [str(expected)] and report["spotlight"] == "permission_denied"
    with pytest.raises(PolicyError, match="literal filename"):
        discovery.search(scope, '" OR *', runner=runner)
    assert len(runner.calls) == 2


def test_duplicate_hashing_skips_aliases_and_distinguishes_same_size(scope: Scope) -> None:
    paths = [scope.root / name for name in ("one é.txt", "two spaces.txt", "different.txt")]
    for filename, data in zip(paths, (b"abcd", b"abcd", b"wxyz"), strict=True):
        filename.write_bytes(data)
    (scope.root / "cloud.icloud").write_bytes(b"abcd")
    (scope.root / "symlink.txt").symlink_to(paths[0])
    report = discovery.duplicates(scope)
    assert report["groups"] == [{"size_bytes": 4, "files": sorted([str(paths[0]), str(paths[1])])}]
    assert report["bytes_hashed"] == 12
    assert all(item.exists() for item in paths)


def test_cloud_placeholder_is_never_eligible() -> None:
    value = SimpleNamespace(
        st_mode=stat.S_IFREG | 0o600, st_size=100, st_blocks=8, st_flags=0x40000000
    )
    assert not discovery.local_file(cast(os.stat_result, value))
    value.st_flags = 0
    value.st_blocks = 0
    assert not discovery.local_file(cast(os.stat_result, value))


def test_mounted_volume_is_refused(scope: Scope, monkeypatch: pytest.MonkeyPatch) -> None:
    original = Scope._directory
    calls = 0

    def device_changed(self: Scope, fd: int) -> Identity:
        nonlocal calls
        calls += 1
        identity = original(self, fd)
        return replace(identity, device=identity.device + 1) if calls == 2 else identity

    monkeypatch.setattr(Scope, "_directory", device_changed)
    with pytest.raises(PolicyError, match="Mounted volumes"):
        discovery.scan(scope)
    with pytest.raises(PolicyError, match="below your home"):
        Scope(scope.home, "/Volumes/External", scope.uid)


def test_scan_file_count_is_bounded(scope: Scope, monkeypatch: pytest.MonkeyPatch) -> None:
    for number in range(5):
        (scope.root / str(number)).touch()
    monkeypatch.setattr(discovery, "_MAX_ENTRIES", 2)
    report = discovery.scan(scope)
    assert report.limited and len(report.files) <= 2


def _approve(engine: Mutations, plan: Plan) -> str:
    token = engine.offer(plan, interactive=True)
    result = engine.execute(plan, f"approve {token.code}", interactive=True)
    return result.status


def test_organizer_preview_collision_and_journaled_move(scope: Scope) -> None:
    image = scope.root / "Photo é.png"
    image.write_bytes(b"photo")
    original_time = image.stat().st_mtime_ns
    category = scope.root / "Images"
    category.mkdir(mode=0o700)
    (category / image.name).write_bytes(b"already there")
    document = scope.root / "document.pdf"
    document.write_bytes(b"document")
    engine = Mutations(scope.home, "Darwin")
    moves, _, _ = organizer.preview(scope)
    assert len(moves) == 2 and image.exists() and document.exists()
    assert not engine.journal.directory.exists()
    planned = next(move for move in moves if move.source == str(image))
    assert planned.destination.endswith("Photo é (1).png")
    assert (
        _approve(
            engine, engine.prepare("move", str(scope.root), planned.source, planned.destination)
        )
        == "verified"
    )
    result = Path(planned.destination)
    assert result.read_bytes() == b"photo" and result.stat().st_mtime_ns == original_time
    assert (category / image.name).read_bytes() == b"already there"
    assert engine.journal.history()[0]["operation"] == "move"


def test_organizer_skips_symlink_category(scope: Scope) -> None:
    (scope.root / "photo.jpg").touch()
    outside = scope.home / "outside"
    outside.mkdir()
    (scope.root / "Images").symlink_to(outside, target_is_directory=True)
    moves, _, skipped = organizer.preview(scope)
    assert not moves and skipped and not list(outside.iterdir())


def test_port_owner_uses_exact_target_and_name() -> None:
    argv = ("/usr/sbin/lsof", "-nP", "-a", "-iTCP:8080", "-sTCP:LISTEN", "-Fpcn")
    runner = Runner({argv: "p123\ncpython\nf4\nn*:8080\n"})
    assert extended.port_owner(8080, runner=runner)["owners"] == [{"pid": 123, "command": "python"}]
    with pytest.raises(PolicyError):
        extended.port_owner(0, runner=runner)
    assert runner.calls == [argv]


def test_local_network_and_explicit_https_probe() -> None:
    commands: dict[tuple[str, ...], str | ToolError] = {
        ("/sbin/ifconfig", "-l"): "lo0 en0\n",
        ("/usr/sbin/scutil", "--dns"): "  nameserver[0] : 192.0.2.5\n",
        ("/sbin/route", "-n", "get", "default"): ToolError(ErrorCode.PERMISSION_DENIED, "denied"),
    }
    runner = Runner(commands)
    report = extended.network_report(runner=runner)
    assert report["dns"] == {"nameservers": ["192.0.2.5"], "available": True}
    assert isinstance(report["default_route"], dict)
    assert len(runner.calls) == 3 and all("curl" not in argv[0] for argv in runner.calls)


def test_outdated_json_is_bounded(scope: Scope, monkeypatch: pytest.MonkeyPatch) -> None:
    executable = scope.root / "brew"
    executable.touch()
    monkeypatch.setattr(extended, "_BREW_PATHS", (executable,))
    monkeypatch.setattr(extended, "_brew_runtime_ready", lambda _: True)
    argv = (str(executable), "outdated", "--json=v2")
    runner = Runner({argv: '{"formulae":[{"name":"python@3.12"}],"casks":[{"name":"firefox"}]}'})
    result = extended.outdated(runner=runner)
    assert result["formulae"] == ["python@3.12"] and result["casks"] == ["firefox"]
    assert runner.calls == [argv]
    monkeypatch.setattr(extended, "_brew_runtime_ready", lambda _: False)
    with pytest.raises(PolicyError, match="installed runtime"):
        extended.outdated(runner=runner)
    assert runner.calls == [argv]


def test_reveal_requires_approval_and_does_not_launch_file(scope: Scope) -> None:
    target = scope.root / "photo é.png"
    target.write_bytes(b"fixture")
    argv = ("/usr/bin/open", "-R", str(target))
    runner = Runner({argv: ""})
    engine = Mutations(scope.home, "Darwin", native=Native(desktop_runner=runner))
    plan = engine.prepare("reveal", str(scope.root), target.name)
    assert not runner.calls and not engine.journal.directory.exists()
    with pytest.raises(PolicyError):
        engine.offer(plan, interactive=False)
    assert _approve(engine, plan) == "uncertain"
    assert runner.calls == [argv] and engine.journal.history()[0]["operation"] == "reveal"


def test_launch_requires_installed_bundle_and_exact_approval(
    scope: Scope, monkeypatch: pytest.MonkeyPatch
) -> None:
    applications = scope.home / "Apps"
    applications.mkdir()
    target = applications / "Fixture App.app"
    (target / "Contents").mkdir(parents=True)
    (target / "Contents" / "Info.plist").touch()
    monkeypatch.setattr(desktop, "APP_ROOTS", (applications,))
    with pytest.raises(PolicyError, match="unavailable"):
        desktop.application("Missing App")
    argv = ("/usr/bin/open", "-a", str(target))
    runner = Runner({argv: ""})
    native = Native(desktop_runner=runner, app_running=lambda path: path == str(target))
    engine = Mutations(scope.home, "Darwin", native=native)
    plan = engine.prepare_desktop("launch", "Fixture App")
    assert plan.native_target == str(target) and not runner.calls
    with pytest.raises(PolicyError, match="not authorized"):
        engine.offer(plan, interactive=True, origin="mcp")
    assert _approve(engine, plan) == "verified"
    assert runner.calls == [argv]


def test_selected_shortcut_uuid_is_bound(scope: Scope) -> None:
    identifier = "c1234567-1234-1234-1234-123456789abc"
    list_argv = ("/usr/bin/shortcuts", "list", "--show-identifiers")
    run_argv = ("/usr/bin/shortcuts", "run", identifier)
    runner = Runner({list_argv: f"Fixture shortcut ({identifier})\n", run_argv: ""})
    engine = Mutations(scope.home, "Darwin", native=Native(desktop_runner=runner))
    plan = engine.prepare_desktop("run_shortcut", identifier)
    challenge = engine.offer(plan, interactive=True)
    runner.outputs[list_argv] = f"Changed shortcut ({identifier})\n"
    with pytest.raises(PolicyError, match="changed after preview"):
        engine.execute(plan, f"approve {challenge.code}", interactive=True)
    assert run_argv not in runner.calls
    assert _approve(engine, engine.prepare_desktop("run_shortcut", identifier)) == "verified"
    assert runner.calls[-1] == run_argv


def test_performance_uses_dispatch_pressure_flags_and_preserves_swap_units() -> None:
    denied = ToolError(ErrorCode.PERMISSION_DENIED, "denied")
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "apple_silicon_vm_stat.txt"
    runner = Runner(
        {
            ("/usr/bin/vm_stat",): fixture.read_text(),
            ("/usr/sbin/sysctl", "-n", "hw.memsize"): denied,
            ("/bin/ps", "-A", "-o", "pid=,pcpu=,rss="): denied,
            ("/usr/bin/pmset", "-g", "batt"): denied,
            ("/usr/bin/memory_pressure", "-Q"): "System-wide memory free percentage: 42%\n",
            ("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"): "2\n",
            (
                "/usr/sbin/sysctl",
                "-n",
                "vm.swapusage",
            ): "total = 1024.00M used = 12.00M free = 1012.00M",
        }
    )
    report = extended.performance(runner=runner)
    assert report["pressure_level"] == "warning"
    assert report["memory_free_percent"] == 42
    assert report["swap"] == {"total": "1024.00M", "used": "12.00M", "free": "1012.00M"}


def test_https_probe_is_fixed_and_does_not_follow_redirects() -> None:
    argv = (
        "/usr/bin/curl",
        "--disable",
        "--noproxy",
        "*",
        "--head",
        "--silent",
        "--show-error",
        "--output",
        "/dev/null",
        "--write-out",
        "%{http_code}",
        "--max-time",
        "5",
        "https://www.apple.com/",
    )
    runner = Runner({argv: "301"})
    result = extended.probe_network(runner=runner)
    assert result["http_status"] == 301 and runner.calls == [argv]


def test_package_root_refuses_indexing_before_native_call(scope: Scope) -> None:
    package = scope.root / "Example.app"
    package.mkdir()
    nested = Scope(scope.home, str(package), scope.uid)
    runner = Runner({})
    with pytest.raises(PolicyError, match="package interiors"):
        discovery.search(nested, "data", runner=runner)
    assert not runner.calls
