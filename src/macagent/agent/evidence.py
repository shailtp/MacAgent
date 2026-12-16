import math
import re

from pydantic import BaseModel, Field, JsonValue

from macagent.tools.contracts import ToolResult

SOURCES = {
    "system": "sw_vers and uname -m",
    "memory": "vm_stat",
    "memory_capacity": "sysctl hw.memsize",
    "processes": "ps",
    "disk": "df -kP /",
    "battery": "pmset -g batt",
    "ports": "lsof",
    "network": "scutil --nwi",
    "homebrew": "local Homebrew inventory",
}


class Evidence(BaseModel):
    tool: str
    source: str
    observations: list[str] = Field(default_factory=list)


def _number(value: JsonValue, *, signed: bool = False) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if abs(value) > 10**24 or not math.isfinite(value) or (value < 0 and not signed):
        return None
    return value


def _quantity(label: str, value: JsonValue, unit: str = "", *, signed: bool = False) -> str | None:
    number = _number(value, signed=signed)
    return None if number is None else f"{label} {number:,}{unit}."


def _list(value: JsonValue) -> list[JsonValue]:
    return value if isinstance(value, list) else []


def _snapshot(tool: str, data: dict[str, JsonValue]) -> list[str | None]:
    match tool:
        case "system":
            version = data.get("version")
            architecture = data.get("reported_architecture")
            if isinstance(version, str) and re.fullmatch(r"[0-9]{1,4}(\.[0-9]{1,4}){1,2}", version):
                arch = f" on {architecture}" if architecture in ("arm64", "x86_64") else ""
                return [f"macOS {version}{arch}."]
        case "memory":
            pages = data.get("pages")
            return [
                _quantity("Free VM pages", pages.get("free")) if isinstance(pages, dict) else None,
                _quantity("VM page size", data.get("page_size_bytes"), " bytes"),
            ]
        case "memory_capacity":
            return [_quantity("Physical memory", data.get("physical_memory_bytes"), " bytes")]
        case "processes":
            lines = [_quantity("Visible processes", data.get("visible_processes"))]
            for row in _list(data.get("top_by_cpu"))[:5]:
                if isinstance(row, dict) and type(pid := row.get("pid")) is int and 0 < pid < 2**32:
                    lines.append(_quantity(f"PID {pid} CPU", row.get("cpu_percent"), "%"))
            return lines
        case "disk":
            return [
                _quantity(
                    "Root filesystem available", data.get("available_kib"), " KiB", signed=True
                ),
                _quantity("Root filesystem capacity used", data.get("capacity_percent"), "%"),
            ]
        case "battery":
            if data.get("battery_present") is False:
                return ["No internal battery reported."]
            return [
                _quantity("Internal battery charge", level, "%")
                for level in _list(data.get("charge_percent"))[:4]
                if type(level) is int and 0 <= level <= 100
            ]
        case "ports":
            lines = [_quantity("Visible TCP port and PID pairs", data.get("visible_pairs"))]
            for row in _list(data.get("listeners"))[:10]:
                if isinstance(row, dict):
                    pid, port = row.get("pid"), row.get("port")
                    if (
                        type(pid) is int
                        and 0 < pid < 2**32
                        and type(port) is int
                        and 0 < port < 65536
                    ):
                        lines.append(f"TCP port {port} is visible for PID {pid}.")
            return lines
        case "network":
            interfaces = data.get("interfaces")
            if isinstance(interfaces, list):
                return [f"Interfaces reported in local network state {len(interfaces)}."]
        case "homebrew":
            installs = data.get("installations")
            if isinstance(installs, list):
                formulae = sum(
                    len(_list(item.get("formulae"))) for item in installs if isinstance(item, dict)
                )
                casks = sum(
                    len(_list(item.get("casks"))) for item in installs if isinstance(item, dict)
                )
                return [
                    f"Standard Homebrew installations {len(installs)}, "
                    f"with {formulae} formulae and {casks} casks."
                ]
    return []


def observed(tool: str, result: ToolResult) -> Evidence | None:
    if result.error is not None or result.tool != tool:
        return None
    observations = [line for line in _snapshot(tool, result.evidence) if line is not None]
    if not observations:
        return None
    return Evidence(tool=tool, source=SOURCES[tool], observations=observations)
