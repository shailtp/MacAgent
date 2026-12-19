import importlib
import re
import stat
import time
import unicodedata
import uuid
from pathlib import Path

from macagent.execution.runner import NativeRunner, run_native
from macagent.security.paths import Identity, PolicyError
from macagent.tools.extended import invoke

APP_ROOTS = (
    Path("/Applications"),
    Path("/System/Applications"),
    Path("/System/Applications/Utilities"),
)


def application_candidates(target: str) -> list[Path]:
    value = Path(target)
    if value.is_absolute():
        if value.parent not in APP_ROOTS or not re.fullmatch(r"[\w][\w .()+-]{0,104}", value.name):
            raise PolicyError("Applications must be in a standard macOS application directory.")
        choices = [value]
    else:
        if value.name != target or not re.fullmatch(r"[\w][\w .()+-]{0,100}", target):
            raise PolicyError("Select one installed application by name or absolute bundle path.")
        name = target if target.endswith(".app") else target + ".app"
        choices = [base / name for base in APP_ROOTS]
    return choices


def application(target: str) -> tuple[str, Identity]:
    found = []
    for candidate in application_candidates(target):
        try:
            info = candidate.lstat()
            if (
                candidate.suffix != ".app"
                or not stat.S_ISDIR(info.st_mode)
                or candidate.resolve(strict=True) != candidate
                or getattr(info, "st_flags", 0) & 0x40000000
            ):
                continue
            plist = candidate / "Contents" / "Info.plist"
            meta = plist.lstat()
            if plist.resolve(strict=True) != plist or not stat.S_ISREG(meta.st_mode):
                continue
            found.append((str(candidate), Identity.from_stat(info)))
        except OSError:
            continue
    if len(found) != 1:
        raise PolicyError(
            "The application is unavailable or ambiguous. Select its exact bundle path."
        )
    return found[0]


def shortcut_list(*, runner: NativeRunner = run_native) -> list[dict[str, str]]:
    output = invoke(runner, ("/usr/bin/shortcuts", "list", "--show-identifiers"), timeout=8)
    rows = []
    for line in output.splitlines():
        match = re.fullmatch(r"([^\x00-\x1f\x7f]{1,256}) \(([0-9a-fA-F-]{36})\)", line)
        if match is None or any(unicodedata.category(char).startswith("C") for char in match[1]):
            raise PolicyError(
                "The Shortcuts list was not understood. Check access in the Shortcuts app."
            )
        try:
            identifier = str(uuid.UUID(match[2]))
        except ValueError:
            raise PolicyError("The Shortcuts list contained an invalid identifier.") from None
        rows.append({"id": identifier, "name": match[1]})
    return rows[:200]


def shortcut_identifier(target: str) -> str:
    try:
        return str(uuid.UUID(target))
    except ValueError:
        raise PolicyError("Select the exact shortcut ID from the Shortcuts list.") from None


def shortcut(target: str, *, runner: NativeRunner) -> tuple[str, str]:
    identifier = shortcut_identifier(target)
    found = [row for row in shortcut_list(runner=runner) if row["id"] == identifier]
    if len(found) != 1:
        raise PolicyError("The shortcut is unavailable or ambiguous.")
    return identifier, found[0]["name"]


def request_gui(operation: str, target: str, *, runner: NativeRunner) -> None:
    if operation == "reveal":
        invoke(runner, ("/usr/bin/open", "-R", target), timeout=8)
    elif operation == "launch":
        invoke(runner, ("/usr/bin/open", "-a", target), timeout=8)
    elif operation == "run_shortcut":
        invoke(runner, ("/usr/bin/shortcuts", "run", target), timeout=30)
    else:
        raise PolicyError("Unknown desktop action.")


def app_running(target: str) -> bool:
    try:
        appkit = importlib.import_module("AppKit")
        workspace = appkit.NSWorkspace.sharedWorkspace()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            for app in workspace.runningApplications():
                url = app.bundleURL()
                if url is not None and url.path() == target and not app.isTerminated():
                    return True
            time.sleep(0.1)
    except Exception:
        # AppKit is optional and an unavailable verification must not become success.
        return False
    return False
