import ipaddress
import json
import os
import re
from pathlib import Path
from typing import Any

from macagent.execution.runner import NativeRunner, run_native
from macagent.security.paths import PolicyError
from macagent.tools.contracts import RunContext, ToolCall, ToolError, ToolSpec
from macagent.tools.registry import ToolRegistry


def invoke(
    runner: NativeRunner,
    argv: tuple[str, ...],
    *,
    timeout: int = 4,
    limit: int = 65536,
    empty: bool = False,
) -> str:
    spec = ToolSpec(
        name="native", executables=(argv[0],), timeout_seconds=timeout, max_output_bytes=limit
    )
    return runner(argv, spec, RunContext(os_name="Darwin"), allow_empty_exit_one=empty)


def _status(error: ToolError) -> dict[str, str]:
    return {"status": "unavailable", "code": error.code.value, "detail": str(error)}


def port_owner(port: int, *, runner: NativeRunner = run_native) -> dict[str, object]:
    if not 1 <= port <= 65535:
        raise PolicyError("Enter a TCP port between 1 and 65535.")
    output = invoke(
        runner,
        ("/usr/sbin/lsof", "-nP", "-a", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fpcn"),
        empty=True,
    )
    owners: dict[int, str] = {}
    pid = None
    command = None
    for line in output.splitlines():
        if re.fullmatch(r"p[0-9]{1,10}", line):
            pid = int(line[1:])
            command = None
        elif pid is not None and re.fullmatch(r"c[^\x00-\x1f\x7f]{1,128}", line):
            command = line[1:]
        elif (
            pid is not None
            and command is not None
            and re.fullmatch(rf"n[^\x00-\x1f]+:{port}", line)
        ):
            owners[pid] = command
        elif not re.fullmatch(r"f[0-9]{1,10}", line):
            raise PolicyError("The native TCP listener report was not understood.")
    if output and not owners:
        raise PolicyError("The native TCP listener report was not understood.")
    return {
        "port": port,
        "owners": [{"pid": pid, "command": owners[pid]} for pid in sorted(owners)[:50]],
        "limitations": "Visible TCP listeners only; macOS permissions can hide other owners.",
    }


def _addresses(output: str) -> list[str]:
    values: set[str] = set()
    for candidate in re.findall(r"^\s*nameserver\[\d+\]\s*:\s*(\S+)\s*$", output, re.M):
        try:
            values.add(str(ipaddress.ip_address(candidate)))
        except ValueError:
            continue
    return sorted(values)[:32]


def network_report(*, runner: NativeRunner = run_native) -> dict[str, object]:
    report: dict[str, object] = {}
    checks = {
        "interfaces": ("/sbin/ifconfig", "-l"),
        "dns": ("/usr/sbin/scutil", "--dns"),
        "default_route": ("/sbin/route", "-n", "get", "default"),
    }
    for name, argv in checks.items():
        try:
            output = invoke(runner, argv)
            if name == "interfaces":
                report[name] = {
                    "interfaces": [
                        token
                        for token in output.split()
                        if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,14}", token)
                    ]
                }
            elif name == "dns":
                report[name] = {
                    "nameservers": _addresses(output),
                    "available": "No DNS configuration" not in output,
                }
            else:
                gateway = re.search(r"^\s*gateway:\s*(\S+)\s*$", output, re.M)
                interface = re.search(
                    r"^\s*interface:\s*([A-Za-z][A-Za-z0-9]{0,14})\s*$", output, re.M
                )
                address = None
                if gateway:
                    try:
                        address = str(ipaddress.ip_address(gateway[1]))
                    except ValueError:
                        pass
                report[name] = {
                    "gateway": address,
                    "interface": interface[1] if interface else None,
                }
        except ToolError as error:
            report[name] = _status(error)
    report["limitations"] = (
        "Local configuration only. DNS and route evidence can be restricted by macOS."
    )
    return report


def probe_network(*, runner: NativeRunner = run_native) -> dict[str, object]:
    # No proxy or curl configuration, no redirects, fixed HTTPS endpoint, HEAD only.
    output = invoke(
        runner,
        (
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
        ),
        timeout=7,
    )
    if re.fullmatch(r"[1-5][0-9]{2}", output.strip()) is None:
        raise PolicyError("The HTTPS probe returned no valid HTTP status.")
    return {
        "destination": "https://www.apple.com/",
        "http_status": int(output),
        "limitations": "One HTTPS response does not establish general internet connectivity.",
    }


def performance(*, runner: NativeRunner = run_native) -> dict[str, object]:
    registry = ToolRegistry(runner)
    # Reuse the established native registry for the system metrics.

    checks = [
        registry.execute(ToolCall(name=name), RunContext(os_name="Darwin")).model_dump(mode="json")
        for name in ("memory", "memory_capacity", "processes", "battery")
    ]
    report: dict[str, object] = {"checks": checks}
    try:
        output = invoke(runner, ("/usr/bin/memory_pressure", "-Q"))
        match = re.search(r"^System-wide memory free percentage: ([0-9]{1,3})%\s*$", output, re.M)
        if match is None or not 0 <= int(match[1]) <= 100:
            raise PolicyError("Memory pressure output was not understood.")
        report["memory_free_percent"] = int(match[1])
    except ToolError as error:
        report["memory_free_percent"] = _status(error)
    except PolicyError:
        report["memory_free_percent"] = {"status": "unavailable", "code": "malformed_output"}
    try:
        output = invoke(runner, ("/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"))
        # XNU exposes dispatch memory-pressure flags, rather than its internal level enum.
        levels = {"1": "normal", "2": "warning", "4": "critical"}
        level = levels.get(output.strip())
        report["pressure_level"] = (
            level if level is not None else {"status": "unavailable", "code": "malformed_output"}
        )
    except ToolError as error:
        report["pressure_level"] = _status(error)
    try:
        output = invoke(runner, ("/usr/sbin/sysctl", "-n", "vm.swapusage"))
        match = re.search(
            r"total\s*=\s*([0-9.]+[KMG])\s+used\s*=\s*([0-9.]+[KMG])\s+free\s*=\s*([0-9.]+[KMG])",
            output,
        )
        report["swap"] = (
            {"total": match[1], "used": match[2], "free": match[3]}
            if match
            else {"status": "unavailable", "code": "malformed_output"}
        )
    except ToolError as error:
        report["swap"] = _status(error)
    report["limitations"] = (
        "Free memory, compression and swap evidence describe a snapshot, not a diagnosis. "
        "Pressure reflects the system's ability to satisfy memory demand. "
        "Compression and swap can help reclaim memory; look at Activity Monitor trends. "
        "Battery readings do not establish per-app energy use."
    )
    return report


_BREW_PATHS = (Path("/opt/homebrew/bin/brew"), Path("/usr/local/bin/brew"))


def _brew_runtime_ready(candidate: Path) -> bool:
    # Homebrew may bootstrap portable Ruby if its runtime is missing or stale.
    # Verify the existing vendor runtime to avoid automatically installing executable code.
    try:
        vendor = candidate.resolve(strict=True).parent.parent / "Library" / "Homebrew" / "vendor"
        with (vendor / "portable-ruby-version").open("rb") as stream:
            version = stream.read(80).decode("ascii").strip()
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", version) is None:
            return False
        current = vendor / "portable-ruby" / "current"
        expected = vendor / "portable-ruby" / version
        return (
            current.resolve(strict=True) == expected.resolve(strict=True)
            and os.access(current / "bin" / "ruby", os.X_OK)
            and (vendor / "bundle" / "ruby").is_dir()
        )
    except (OSError, UnicodeError):
        return False


def outdated(*, runner: NativeRunner = run_native) -> dict[str, object]:
    for candidate in _BREW_PATHS:
        if candidate.is_file():
            break
    else:
        raise PolicyError("Homebrew was not found in a standard installation.")
    if not _brew_runtime_ready(candidate):
        raise PolicyError("Homebrew needs its installed runtime checked before running outdated.")
    output = invoke(runner, (str(candidate), "outdated", "--json=v2"), timeout=30, limit=262144)
    try:
        data: Any = json.loads(output)
        result: dict[str, object] = {}
        for kind in ("formulae", "casks"):
            if not isinstance(data[kind], list):
                raise ValueError
            names = []
            for item in data[kind]:
                name = item.get("name")
                if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_.+@/-]{1,128}", name):
                    raise ValueError
                names.append(name)
            result[kind] = sorted(names)[:100]
        result["limitations"] = (
            "Uses Homebrew's available package metadata, which may be cached. "
            "Packages are neither installed nor upgraded."
        )
        return result
    except (ValueError, KeyError, TypeError, AttributeError):
        raise PolicyError("The Homebrew outdated report was not understood.") from None
