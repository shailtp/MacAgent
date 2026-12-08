from pathlib import Path

import pytest

from macagent.tools import native
from macagent.tools.contracts import ErrorCode, ToolError, ToolSpec

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.mark.parametrize(("fixture", "size"), [("apple_silicon", 16384), ("intel", 4096)])
def test_memory_uses_reported_page_size(fixture: str, size: int) -> None:
    result = native.memory_pages((FIXTURES / f"{fixture}_vm_stat.txt").read_text())
    assert result.evidence["page_size_bytes"] == size
    counts = result.evidence["bytes"]
    assert isinstance(counts, dict)
    assert counts["free"] == 100 * size
    assert native.memory_capacity("17179869184\n").evidence["physical_memory_bytes"] == 17179869184


def test_localized_output_never_becomes_a_zero_count() -> None:
    with pytest.raises(ToolError) as raised:
        native.memory_pages((FIXTURES / "localized_vm_stat.txt").read_text())
    assert raised.value.code == ErrorCode.MALFORMED_OUTPUT


def test_battery_desktop_and_laptop() -> None:
    desktop = native.battery((FIXTURES / "intel_desktop_battery.txt").read_text())
    laptop = native.battery((FIXTURES / "apple_silicon_battery.txt").read_text())
    assert desktop.evidence["battery_present"] is False
    assert laptop.evidence["battery_present"] is True
    assert laptop.evidence["charge_percent"] == [41]
    with pytest.raises(ToolError):
        native.battery("Now drawing from 'Battery Power'\nunknown record\n")


def test_processes_rank_and_preserve_cpu_and_rss_units() -> None:
    result = native.processes("1 0.0 123\n12 117.4 320\n11 117.4 200\n")
    assert result.evidence["top_by_cpu"] == [
        {"pid": 11, "cpu_percent": 117.4, "rss_kib": 200},
        {"pid": 12, "cpu_percent": 117.4, "rss_kib": 320},
        {"pid": 1, "cpu_percent": 0.0, "rss_kib": 123},
    ]
    with pytest.raises(ToolError):
        native.processes("13 20,2 543\n")


def test_disk_preserves_df_units_and_apfs_capacity() -> None:
    result = native.disk(
        "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/disk1 90 10 20 33% /\n"
    )
    assert result.evidence == {
        "mount": "/",
        "size_kib": 90,
        "used_kib": 10,
        "available_kib": 20,
        "capacity_percent": 33,
    }


def test_ports_show_only_visible_pid_and_numeric_port() -> None:
    result = native.ports("p20\nf1\nn*:8080\nf2\nn[::1]:8080\np22\nf3\nn192.0.2.1:1090\n")
    assert result.evidence["listeners"] == [{"pid": 22, "port": 1090}, {"pid": 20, "port": 8080}]
    assert native.ports("").evidence["visible_pairs"] == 0
    with pytest.raises(ToolError):
        native.ports("p20\nf2\n")


def test_network_redacts_addresses_and_reports_unavailable_state() -> None:
    result = native.network((FIXTURES / "network.txt").read_text())
    assert result.evidence == {"interfaces": ["en0", "utun1"]}
    assert "192.0.2.1" not in result.model_dump_json()
    with pytest.raises(ToolError) as raised:
        native.network("nwi_state: registration failed (9)\nNo network information\n")
    assert raised.value.code == ErrorCode.UNAVAILABLE
    with pytest.raises(ToolError):
        native.network("Réseau : en0\n")


def test_homebrew_reads_directory_names_without_running_brew(tmp_path: Path) -> None:
    root = tmp_path / "prefix"
    (root / "bin").mkdir(parents=True)
    (root / "bin/brew").write_text("Not executable and never interpreted.")
    (root / "Cellar/python@3.12").mkdir(parents=True)
    (root / "Caskroom/ghostty").mkdir(parents=True)
    (root / "Cellar/fake").symlink_to(tmp_path, target_is_directory=True)
    (root / "Cellar/unrelated").touch()
    spec = ToolSpec(name="homebrew", max_output_bytes=8192, timeout_seconds=2)
    result = native.brew_inventory((root, tmp_path / "missing"), spec)
    assert result.evidence["installations"] == [
        {"prefix": str(root), "formulae": ["python@3.12"], "casks": ["ghostty"]}
    ]
    assert native.brew_inventory((tmp_path / "missing",), spec).evidence["installations"] == []
