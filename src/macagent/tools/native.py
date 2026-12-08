import os
import re
import stat
import time
from collections.abc import Callable
from pathlib import Path

from pydantic import JsonValue

from macagent.execution.runner import NativeRunner
from macagent.tools.contracts import ErrorCode, RunContext, ToolError, ToolResult, ToolSpec

Parser = Callable[[str], ToolResult]
Reader = Callable[[NativeRunner, ToolSpec, RunContext], ToolResult]


def malformed() -> ToolError:
    return ToolError(
        ErrorCode.MALFORMED_OUTPUT, "The native output did not match the expected format."
    )


def system_version(output: str) -> tuple[str, str]:
    version = re.search(r"^ProductVersion:[ \t]*([0-9]+(?:\.[0-9]+){1,2})$", output, re.M)
    build = re.search(r"^BuildVersion:[ \t]*([0-9A-Za-z]+)$", output, re.M)
    if version is None or build is None:
        raise malformed()
    return version[1], build[1]


def system(runner: NativeRunner, spec: ToolSpec, context: RunContext) -> ToolResult:
    deadline = time.monotonic() + spec.timeout_seconds
    version, build = system_version(runner(("/usr/bin/sw_vers",), spec, context))
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ToolError(ErrorCode.TIMEOUT, "The system diagnostic timed out.")
    uname_limit = spec.model_copy(update={"timeout_seconds": remaining})
    architecture = runner(("/usr/bin/uname", "-m"), uname_limit, context).strip()
    if architecture not in {"arm64", "x86_64"}:
        raise ToolError(
            ErrorCode.UNAVAILABLE, "The reported architecture is outside arm64 and x86_64."
        )
    return ToolResult(
        tool="system",
        source="sw_vers and uname -m",
        observation=f"macOS {version} ({build}), reporting {architecture}.",
        evidence={"version": version, "build": build, "reported_architecture": architecture},
        limitations=("Architecture is reported by uname in the current execution environment.",),
    )


def memory_pages(output: str) -> ToolResult:
    page_size = re.search(
        r"^Mach Virtual Memory Statistics: \(page size of ([0-9]{1,8}) bytes\)$", output, re.M
    )
    names = {"free", "active", "inactive", "speculative", "wired down", "occupied by compressor"}
    counts = dict(re.findall(r"^Pages ([a-z ]+):[ \t]*([0-9]{1,20})\.$", output, re.M))
    if (
        page_size is None
        or not int(page_size[1])
        or not {"free", "active", "wired down"} <= counts.keys()
    ):
        raise malformed()
    size = int(page_size[1])
    pages: dict[str, JsonValue] = {}
    sizes: dict[str, JsonValue] = {}
    for name in sorted(names & counts.keys()):
        key = name.replace(" ", "_")
        pages[key] = int(counts[name])
        sizes[key] = int(counts[name]) * size
    return ToolResult(
        tool="memory",
        source="vm_stat",
        observation=f"{int(counts['free']):,} free VM pages at capture time.",
        evidence={"page_size_bytes": size, "pages": pages, "bytes": sizes},
        limitations=("Free pages alone do not measure memory pressure.",),
        next_steps=("Check Activity Monitor's Memory Pressure graph over time.",),
    )


def memory_capacity(output: str) -> ToolResult:
    value = output.strip()
    if not re.fullmatch(r"[0-9]{1,20}", value) or int(value) == 0:
        raise malformed()
    capacity = int(value)
    return ToolResult(
        tool="memory_capacity",
        source="sysctl -n hw.memsize",
        observation=f"{capacity / (1024**3):g} GiB of physical memory.",
        evidence={"physical_memory_bytes": capacity},
    )


def processes(output: str) -> ToolResult:
    rows = []
    for line in output.splitlines():
        match = re.fullmatch(
            r"\s*([0-9]{1,10})\s+([0-9]{1,8}(?:\.[0-9]{1,6})?)\s+([0-9]{1,20})\s*", line
        )
        if match is None:
            raise malformed()
        rows.append((int(match[1]), float(match[2]), int(match[3])))
    if not rows:
        raise malformed()
    top: list[JsonValue] = [
        {"pid": pid, "cpu_percent": cpu, "rss_kib": rss}
        for pid, cpu, rss in sorted(rows, key=lambda row: (-row[1], row[0]))[:5]
    ]
    pid, cpu, _ = max(rows, key=lambda row: (row[1], -row[0]))
    return ToolResult(
        tool="processes",
        source="ps -A -o pid=,pcpu=,rss=",
        observation=(
            f"{len(rows)} visible processes. "
            f"PID {pid} reported the highest CPU value at {cpu:g}%."
        ),
        evidence={"visible_processes": len(rows), "top_by_cpu": top},
        limitations=(
            "ps reports per-process CPU percentages and resident memory in KiB.",
            "This snapshot does not establish sustained CPU use or explain a slowdown.",
        ),
        next_steps=(
            "Compare CPU samples over time and use Activity Monitor to inspect relevant PIDs.",
        ),
    )


def disk(output: str) -> ToolResult:
    lines = output.splitlines()
    if len(lines) != 2 or "1024-blocks" not in lines[0]:
        raise malformed()
    match = re.fullmatch(
        r"\S+\s+([0-9]{1,20})\s+([0-9]{1,20})\s+(-?[0-9]{1,20})\s+([0-9]{1,10})%\s+/\s*",
        lines[1],
    )
    if match is None:
        raise malformed()
    size, used, available, percent = map(int, match.groups())
    return ToolResult(
        tool="disk",
        source="df -kP /",
        observation=f"The root filesystem reports {available / (1024**2):.1f} GiB available.",
        evidence={
            "mount": "/",
            "size_kib": size,
            "used_kib": used,
            "available_kib": available,
            "capacity_percent": percent,
        },
        limitations=("APFS volumes can share container space. This measures the root mount only.",),
        next_steps=("Review System Settings → General → Storage if available space is low.",),
    )


def battery(output: str) -> ToolResult:
    lines = output.splitlines()
    source = (
        re.fullmatch(r"Now drawing from '(AC Power|Battery Power|UPS Power)'", lines[0])
        if lines
        else None
    )
    if source is None:
        raise malformed()
    if len(lines) == 1:
        if source[1] == "Battery Power":
            raise malformed()
        return ToolResult(
            tool="battery",
            source="pmset -g batt",
            observation="No internal battery reported.",
            evidence={"battery_present": False, "power_source": source[1]},
        )
    charges: list[JsonValue] = []
    for line in lines[1:]:
        if re.match(r"^\s*-?UPS(?:[-\s]|$)", line):
            continue
        if re.match(r"^\s*-?InternalBattery-[0-9]+\b.*\bpresent: false\s*$", line):
            continue
        charge = re.match(r"^\s*-?InternalBattery-[0-9]+\b[^\t]*\t\s*([0-9]{1,3})%;", line)
        if charge is None or int(charge[1]) > 100:
            raise malformed()
        charges.append(int(charge[1]))
    return ToolResult(
        tool="battery",
        source="pmset -g batt",
        observation=(
            "Internal battery charge: " + ", ".join(f"{n}%" for n in charges) + "."
            if charges
            else "No internal battery reported."
        ),
        evidence={
            "battery_present": bool(charges),
            "power_source": source[1],
            "charge_percent": charges,
        },
        limitations=("Charge and power source are a point-in-time reading.",),
    )


def ports(output: str) -> ToolResult:
    listeners: set[tuple[int, int]] = set()
    pid: int | None = None
    expect_name = False
    for line in output.splitlines():
        if re.fullmatch(r"p[0-9]{1,10}", line) and not expect_name:
            pid = int(line[1:])
        elif re.fullmatch(r"f[0-9]{1,10}", line) and pid is not None and not expect_name:
            expect_name = True
        elif pid is not None and expect_name and line.startswith("n"):
            match = re.fullmatch(
                r"n(?:\*|[0-9.]+|\[[0-9a-fA-F:.]+(?:%[a-zA-Z0-9]+)?\]):([0-9]{1,5})", line
            )
            if match is None or not 1 <= int(match[1]) <= 65535:
                raise malformed()
            listeners.add((int(match[1]), pid))
            expect_name = False
        else:
            raise malformed()
    if expect_name or (output and not listeners):
        raise malformed()
    rows: list[JsonValue] = [{"port": port, "pid": pid} for port, pid in sorted(listeners)[:50]]
    return ToolResult(
        tool="ports",
        source="lsof (numeric TCP listeners)",
        observation=f"{len(listeners)} visible TCP port and PID pairs.",
        evidence={"visible_pairs": len(listeners), "listeners": rows},
        limitations=(
            "Shows up to 50 pairs. macOS permissions can hide listeners from this account.",
        ),
    )


def network(output: str) -> ToolResult:
    if "registration failed" in output.lower():
        raise ToolError(ErrorCode.UNAVAILABLE, "scutil could not access macOS network state.")
    if output.strip() == "No network information":
        raise ToolError(ErrorCode.UNAVAILABLE, "macOS reported no network information.")
    lines = [line for line in output.splitlines() if line.startswith("Network interfaces:")]
    if len(lines) != 1:
        raise malformed()
    interfaces: list[JsonValue] = []
    for name in lines[0].partition(":")[2].split():
        if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9]{0,14}", name):
            raise malformed()
        interfaces.append(name)
    return ToolResult(
        tool="network",
        source="scutil --nwi",
        observation=f"macOS reported {len(interfaces)} interfaces in its network state.",
        evidence={"interfaces": interfaces},
        limitations=("Local interface state does not measure internet connectivity.",),
    )


def network_state(runner: NativeRunner, spec: ToolSpec, context: RunContext) -> ToolResult:
    try:
        output = runner(("/usr/sbin/scutil", "--nwi"), spec, context)
    except ToolError as error:
        if error.code not in {ErrorCode.COMMAND_FAILED, ErrorCode.UNAVAILABLE}:
            raise
        raise ToolError(
            ErrorCode.UNAVAILABLE, "scutil could not access macOS network state."
        ) from None
    return network(output)


BREW_ROOTS = (Path("/opt/homebrew"), Path("/usr/local"))


def brew_inventory(roots: tuple[Path, ...], spec: ToolSpec) -> ToolResult:
    deadline = time.monotonic() + spec.timeout_seconds
    installations: list[JsonValue] = []
    entries = 0
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    for root in roots:
        try:
            prefix_fd = os.open(root, flags)
        except FileNotFoundError:
            continue
        try:
            try:
                brew_mode = os.stat("bin/brew", dir_fd=prefix_fd).st_mode
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(brew_mode):
                continue
            inventory: dict[str, JsonValue] = {"prefix": str(root)}
            for directory, kind in (("Cellar", "formulae"), ("Caskroom", "casks")):
                names: list[JsonValue] = []
                try:
                    fd = os.open(directory, flags, dir_fd=prefix_fd)
                except FileNotFoundError:
                    inventory[kind] = names
                    continue
                try:
                    with os.scandir(fd) as listing:
                        for entry in listing:
                            if time.monotonic() >= deadline:
                                raise ToolError(
                                    ErrorCode.TIMEOUT, "Reading Homebrew inventory timed out."
                                )
                            entries += 1
                            if entries > 4096:
                                raise ToolError(
                                    ErrorCode.OUTPUT_LIMIT,
                                    "Homebrew inventory exceeded 4096 entries.",
                                )
                            if re.fullmatch(
                                r"[a-zA-Z0-9][a-zA-Z0-9_.+@-]{0,127}", entry.name
                            ) and entry.is_dir(follow_symlinks=False):
                                names.append(entry.name)
                finally:
                    os.close(fd)
                inventory[kind] = sorted(names, key=str)
            installations.append(inventory)
        finally:
            os.close(prefix_fd)
    return ToolResult(
        tool="homebrew",
        source="local Homebrew Cellar and Caskroom directories",
        observation=f"{len(installations)} Homebrew installations found in standard prefixes.",
        evidence={"installations": installations},
        limitations=(
            "Directory names are inventory evidence. Custom prefixes are outside this check.",
        ),
    )


def homebrew(_runner: NativeRunner, spec: ToolSpec, _context: RunContext) -> ToolResult:
    return brew_inventory(BREW_ROOTS, spec)


def command(argv: tuple[str, ...], parse: Parser, *, allow_empty_exit_one: bool = False) -> Reader:
    def read(runner: NativeRunner, spec: ToolSpec, context: RunContext) -> ToolResult:
        return parse(runner(argv, spec, context, allow_empty_exit_one=allow_empty_exit_one))

    return read
