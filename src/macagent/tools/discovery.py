import hashlib
import os
import stat
import time
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from macagent.execution.runner import NativeRunner, run_native
from macagent.security.paths import Identity, PolicyError, Scope
from macagent.tools.contracts import RunContext, ToolError, ToolSpec

_MAX_ENTRIES = 5000
_MAX_DEPTH = 8
_MAX_RESULTS = 50
_FILE_BUDGET = 32 * 1024**2
_TOTAL_BYTES = 128 * 1024**2
_DATALESS = 0x40000000


def local_file(value: os.stat_result) -> bool:
    flags = getattr(value, "st_flags", 0)
    return (
        stat.S_ISREG(value.st_mode)
        and not flags & _DATALESS
        and (value.st_size == 0 or value.st_blocks * 512 >= value.st_size)
    )


def _eligible_name(name: str) -> bool:
    return not name.casefold().endswith(
        (".icloud", ".app", ".bundle", ".photoslibrary")
    ) and not any(unicodedata.category(char).startswith("C") for char in name)


@dataclass(frozen=True)
class File:
    path: Path
    identity: Identity


@dataclass
class Scan:
    files: list[File] = field(default_factory=list)
    entries: int = 0
    skipped: int = 0
    limited: bool = False


def _validate_scan_root(scope: Scope) -> None:
    if not all(_eligible_name(part) for part in scope.root.relative_to(scope.home).parts):
        raise PolicyError("Choose a scope outside application and media package interiors.")


def scan(scope: Scope, *, recursive: bool = True, seconds: float = 3) -> Scan:
    _validate_scan_root(scope)
    report = Scan()
    deadline = time.monotonic() + seconds

    def walk(directory: Path, depth: int) -> None:
        with scope.directory(directory) as (fd, identity), os.scandir(fd) as listing:
            for child in listing:
                if report.entries >= _MAX_ENTRIES or time.monotonic() >= deadline:
                    report.limited = True
                    return
                report.entries += 1
                path = directory / child.name
                try:
                    scope.target(str(path))
                    value = child.stat(follow_symlinks=False)
                    if (
                        not _eligible_name(child.name)
                        or value.st_uid != scope.uid
                        or value.st_dev != identity.device
                    ):
                        report.skipped += 1
                    elif stat.S_ISDIR(value.st_mode):
                        if getattr(value, "st_flags", 0) & _DATALESS:
                            report.skipped += 1
                        elif recursive and depth < _MAX_DEPTH:
                            walk(path, depth + 1)
                        elif recursive:
                            report.limited = True
                    elif local_file(value) and value.st_nlink == 1 and not value.st_mode & 0o022:
                        report.files.append(File(path, Identity.from_stat(value)))
                    else:
                        report.skipped += 1
                except (OSError, PolicyError):
                    report.skipped += 1

    walk(scope.root, 0)
    report.files.sort(key=lambda item: str(item.path))
    return report


def _indexed_file(scope: Scope, path: str) -> File | None:
    try:
        if not Path(path).is_absolute():
            return None
        target = scope.target(path)
        if not all(_eligible_name(part) for part in target.relative_to(scope.root).parts):
            return None
        with scope.parent(target) as entry:
            value = os.stat(entry.name, dir_fd=entry.parent_fd, follow_symlinks=False)
            if not local_file(value):
                return None
            return File(target, scope.file(entry))
    except (OSError, PolicyError):
        return None


def validate_term(term: str) -> str:
    term = term.strip()
    if (
        not 1 <= len(term) <= 80
        or term.startswith("-")
        or not all(char.isalnum() or char in " ._-()" for char in term)
    ):
        raise PolicyError("Use a short literal filename fragment, without Spotlight operators.")
    return term


def search(scope: Scope, term: str, *, runner: NativeRunner = run_native) -> dict[str, object]:
    term = validate_term(term)
    # Verify the root before invoking Spotlight, which otherwise searches any supplied location.
    _validate_scan_root(scope)
    with scope.directory(scope.root):
        pass
    results: set[Path] = set()
    index_state = "available"
    index_limited = False
    try:
        output = runner(
            ("/usr/bin/mdfind", "-0", "-onlyin", str(scope.root), "-name", term),
            ToolSpec(
                name="spotlight",
                max_output_bytes=65536,
                timeout_seconds=3,
                executables=("/usr/bin/mdfind",),
            ),
            RunContext(os_name="Darwin"),
        )
        index_deadline = time.monotonic() + 2
        candidates = output.rstrip("\0").split("\0")
        index_limited = len(candidates) > 500
        for candidate in candidates[:500]:
            if time.monotonic() >= index_deadline:
                index_limited = True
                break
            match = _indexed_file(scope, candidate)
            if match is not None and term.casefold() in match.path.name.casefold():
                results.add(match.path)
    except ToolError as error:
        index_state = error.code.value
    bounded = scan(scope)
    results.update(
        item.path for item in bounded.files if term.casefold() in item.path.name.casefold()
    )
    return {
        "matches": [str(path) for path in sorted(results)[:_MAX_RESULTS]],
        "spotlight": index_state,
        "skipped": bounded.skipped,
        "limited": bounded.limited or index_limited or len(results) > _MAX_RESULTS,
        "limitations": (
            "Spotlight indexing can be incomplete. The scoped fallback is bounded and "
            "skips inaccessible or cloud-only files. Review folder-specific access "
            "if results are missing."
        ),
    }


def _digest(scope: Scope, item: File, deadline: float) -> str | None:
    try:
        with scope.parent(item.path) as entry:
            before = os.stat(entry.name, dir_fd=entry.parent_fd, follow_symlinks=False)
            if not local_file(before) or scope.file(entry) != item.identity:
                return None
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            fd = os.open(entry.name, flags, dir_fd=entry.parent_fd)
            with os.fdopen(fd, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if not local_file(opened) or Identity.from_stat(opened) != item.identity:
                    return None
                digest = hashlib.sha256()
                left = item.identity.size
                while left:
                    if time.monotonic() >= deadline:
                        return None
                    block = stream.read(min(65536, left))
                    if not block:
                        return None
                    left -= len(block)
                    digest.update(block)
                if stream.read(1) or Identity.from_stat(os.fstat(stream.fileno())) != item.identity:
                    return None
                if entry.identity() != item.identity:
                    return None
                return digest.hexdigest()
    except (OSError, PolicyError):
        return None


def duplicates(scope: Scope) -> dict[str, object]:
    bounded = scan(scope)
    sizes: dict[int, list[File]] = defaultdict(list)
    for item in bounded.files:
        sizes[item.identity.size].append(item)
    groups: dict[tuple[int, str], list[File]] = defaultdict(list)
    deadline = time.monotonic() + 5
    hashed = 0
    for size, items in sorted(sizes.items()):
        if len(items) < 2:
            continue
        for item in items:
            if size > _FILE_BUDGET or hashed + size > _TOTAL_BYTES or time.monotonic() >= deadline:
                bounded.limited = True
                continue
            hashed += size
            digest = _digest(scope, item, deadline)
            if digest is None:
                bounded.skipped += 1
            else:
                groups[(size, digest)].append(item)
    verified = []
    remaining = _MAX_RESULTS
    for (size, _), items in groups.items():
        if remaining < 2:
            bounded.limited = True
            break
        if len(items) < 2:
            continue
        confirmed = []
        for item in items:
            try:
                with scope.parent(item.path) as entry:
                    if scope.file(entry) == item.identity:
                        confirmed.append(str(item.path))
            except (OSError, PolicyError):
                bounded.skipped += 1
        if len(confirmed) > 1:
            verified.append({"size_bytes": size, "files": confirmed[:remaining]})
            if len(confirmed) > remaining:
                bounded.limited = True
            remaining -= min(len(confirmed), remaining)
    return {
        "groups": verified[:_MAX_RESULTS],
        "bytes_hashed": hashed,
        "skipped": bounded.skipped,
        "limited": bounded.limited or len(verified) > _MAX_RESULTS,
        "limitations": (
            "Equal SHA-256 and size at the snapshot. Recheck before acting; "
            "files are never moved or deleted by this command."
        ),
    }
