import errno
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from macagent.security.paths import PolicyError, Scope
from macagent.tools.discovery import scan

_CATEGORIES = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".heic", ".webp", ".tiff"},
    "Documents": {".pdf", ".txt", ".docx", ".md", ".rtf", ".xlsx", ".csv", ".pptx"},
    "Archives": {".zip", ".tar", ".gz", ".7z", ".rar"},
    "Media": {".mp4", ".mov", ".mp3", ".wav", ".m4a"},
    "Installers": {".dmg", ".pkg"},
}


@dataclass(frozen=True)
class Move:
    source: str
    destination: str
    folder: str


def _category(path: Path) -> str:
    return next(
        (name for name, extensions in _CATEGORIES.items() if path.suffix.casefold() in extensions),
        "Other",
    )


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def preview(scope: Scope) -> tuple[list[Move], bool, int]:
    report = scan(scope, recursive=False)
    moves: list[Move] = []
    reserved: set[str] = set()
    for item in report.files[:50]:
        folder = _category(item.path)
        target = scope.target(folder)
        try:
            with scope.directory(target):
                exists = True
        except FileNotFoundError:
            exists = False
        except (OSError, PolicyError):
            report.skipped += 1
            continue
        for serial in range(100):
            name = (
                item.path.name if serial == 0 else f"{item.path.stem} ({serial}){item.path.suffix}"
            )
            destination = target / name
            key = _key(str(destination))
            if key in reserved:
                continue
            if exists:
                try:
                    with scope.parent(destination) as entry:
                        if entry.identity() is not None:
                            continue
                except OSError as error:
                    if error.errno != errno.ENOENT:
                        report.skipped += 1
                        break
            elif target.exists() or target.is_symlink():
                report.skipped += 1
                break
            reserved.add(key)
            moves.append(Move(str(item.path), str(destination), folder))
            break
        else:
            report.skipped += 1
    return moves, report.limited or len(report.files) > 50, report.skipped
