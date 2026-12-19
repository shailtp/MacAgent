import json
import re
from pathlib import Path
from typing import Literal

from macagent.providers.base import Message

Mode = Literal["ask", "plan"]
TOOL_TOPICS = {
    "system": r"macos|version|architecture|apple silicon|intel|system",
    "memory": r"memory|ram|swap|vm|slow|performance|sluggish",
    "memory_capacity": r"memory|ram|physical memory",
    "processes": r"cpu|process(?:es)?|slow|performance|sluggish|fan",
    "disk": r"disk|storage|space|ssd|slow|performance|sluggish",
    "battery": r"battery|power|charge",
    "ports": r"port[s]?|listen(?:er|ers|ing)?|tcp",
    "network": r"network|internet|wifi|wi-fi|ethernet|connectivity",
    "homebrew": r"homebrew|brew|formulae|casks?|packages?",
}
SYSTEM = (
    "Select exactly one next read-only diagnostic from the user data's available_tools list. "
    "Use previous check statuses to avoid repeating checks. Use finish when the available "
    "evidence or plan is adequate, or clarify if you need a narrower request. Return only "
    "JSON with a tool name and an empty arguments object, such as "
    '{"tool":"finish","arguments":{}}. '
    "Never compose a diagnosis, suggest a command, or request changes. The CLI writes the answer."
)


def requested_tools(query: str, previous: tuple[str, ...] = ()) -> tuple[str, ...]:
    if re.search(r"\b(?:diagnose|diagnostics|health check|system overview)\b", query, re.I):
        return tuple(TOOL_TOPICS)
    selected = tuple(
        name for name, terms in TOOL_TOPICS.items() if re.search(rf"\b(?:{terms})\b", query, re.I)
    )
    if selected:
        return selected
    if re.fullmatch(
        r"(?:please\s+)?(?:again|recheck|check again|same|same again|and now|"
        r"what changed|what about that)[.!? ]*",
        query.strip(),
        re.I,
    ):
        return tuple(name for name in TOOL_TOPICS if name in previous)
    return ()


def messages_for(
    mode: Mode,
    cwd: Path | None,
    home: Path,
    version: str,
    tools: tuple[str, ...],
    history: list[tuple[str, str]],
) -> tuple[Message, ...]:
    if cwd is None:
        cwd_category = "unknown"
    elif cwd == home:
        cwd_category = "home"
    elif cwd.is_relative_to(home):
        cwd_category = "under_home"
    else:
        cwd_category = "outside_home"
    safe_version = version if re.fullmatch(r"[0-9]{1,4}(\.[0-9]{1,4}){1,2}", version) else "unknown"
    context = {
        "mode": mode,
        "cwd_category": cwd_category,
        "macos_version": safe_version,
        "requested_topics": tools,
        "available_tools": tools,
        "check_statuses": [{"tool": name, "status": status} for name, status in history],
    }
    return Message("system", SYSTEM), Message("user", json.dumps(context, separators=(",", ":")))
