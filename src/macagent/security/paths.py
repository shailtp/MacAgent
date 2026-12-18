import os
import pwd
import stat
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


class PolicyError(Exception):
    """A fixed user-facing message that never echoes untrusted inputs."""


def account_home() -> Path:
    try:
        return Path(pwd.getpwuid(os.geteuid()).pw_dir).resolve(strict=True)
    except KeyError:
        raise PolicyError("Could not verify the current account home directory.") from None


def _parts(text: str) -> tuple[str, ...]:
    if not text or text.startswith("//") or len(text) > 4096:
        raise PolicyError("Use a single valid path.")
    if any(unicodedata.category(char).startswith("C") for char in text):
        raise PolicyError("Path contains unsupported characters.")
    parts = tuple(text.removeprefix("/").split("/"))
    if any(part in {"", ".", ".."} for part in parts):
        raise PolicyError("Empty components and path traversal are denied.")
    return parts


def _public(parts: tuple[str, ...]) -> None:
    for part in parts:
        name = unicodedata.normalize("NFKC", part).casefold()
        if (
            name.startswith(".")
            or name.endswith(".icloud")
            or name in {"library", "applications", "public"}
        ):
            raise PolicyError("Hidden and protected locations are outside the mutation scope.")


@dataclass(frozen=True)
class Identity:
    device: int
    inode: int
    mode: int
    uid: int
    links: int
    size: int
    modified: int
    birth: int
    flags: int = 0

    @classmethod
    def from_stat(cls, value: os.stat_result) -> "Identity":
        return cls(
            value.st_dev,
            value.st_ino,
            value.st_mode,
            value.st_uid,
            value.st_nlink,
            value.st_size,
            value.st_mtime_ns,
            int(getattr(value, "st_birthtime", 0) * 10**9),
            getattr(value, "st_flags", 0),
        )

    def directory_key(self) -> tuple[int, int, int, int, int]:
        return self.device, self.inode, self.mode, self.uid, self.birth


@dataclass(frozen=True)
class Entry:
    parent_fd: int
    name: str
    parent: Identity

    def identity(self) -> Identity | None:
        try:
            value = os.stat(self.name, dir_fd=self.parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return None
        return Identity.from_stat(value)


class Scope:
    def __init__(self, home: Path, root: str, uid: int) -> None:
        _parts(root)
        self.home = home
        self.root = Path(root)
        self.uid = uid
        if self.root == home or not self.root.is_relative_to(home):
            raise PolicyError("Choose an explicit directory below your home directory.")
        _public(self.root.relative_to(home).parts)

    def target(self, value: str) -> Path:
        _parts(value)
        target = self.root / value
        if target == self.root or not target.is_relative_to(self.root):
            raise PolicyError("The target is outside the approved directory.")
        _public(target.relative_to(self.home).parts)
        return target

    @contextmanager
    def parent(self, target: Path) -> Iterator[Entry]:
        with self.directory(target.parent) as (fd, identity):
            yield Entry(fd, target.name, identity)

    @contextmanager
    def directory(self, path: Path) -> Iterator[tuple[int, Identity]]:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(self.home, flags)
        try:
            top = self._directory(fd)
            current = top
            for component in path.relative_to(self.home).parts:
                pending = os.stat(component, dir_fd=fd, follow_symlinks=False)
                if getattr(pending, "st_flags", 0) & 0x40000000:
                    raise PolicyError("Cloud-only directories are outside the local scope.")
                child = os.open(component, flags, dir_fd=fd)
                os.close(fd)
                fd = child
                current = self._directory(fd)
                if current.device != top.device:
                    raise PolicyError("Mounted volumes are outside the mutation scope.")
            yield fd, current
        finally:
            os.close(fd)

    def _directory(self, fd: int) -> Identity:
        value = Identity.from_stat(os.fstat(fd))
        if value.uid != self.uid or value.mode & 0o022 or value.flags & 0x40000000:
            raise PolicyError("Directories must be user-owned and writable only by their owner.")
        return value

    def file(self, entry: Entry) -> Identity:
        value = entry.identity()
        if (
            value is None
            or not stat.S_ISREG(value.mode)
            or value.uid != self.uid
            or value.flags & 0x40000000
            or value.links != 1
            or value.device != entry.parent.device
            or value.mode & (stat.S_ISUID | stat.S_ISGID | 0o022)
        ):
            raise PolicyError(
                "Only user-owned regular files without other writers or aliases are allowed."
            )
        return value
