import ctypes
import errno
import importlib
import os
import select
import signal
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from macagent.security.paths import Entry, PolicyError

_RENAME_EXCL = 0x00000004
_PROC_PIDTBSDINFO = 3


def rename_exclusive(source: Entry, destination: Entry) -> None:
    try:
        rename = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True).renameatx_np
    except (AttributeError, OSError):
        raise PolicyError("Atomic no-overwrite rename is unavailable on this system.") from None
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if (
        rename(
            source.parent_fd,
            os.fsencode(source.name),
            destination.parent_fd,
            os.fsencode(destination.name),
            _RENAME_EXCL,
        )
        != 0
    ):
        raise OSError(ctypes.get_errno(), "Atomic rename failed.")


def trash_available() -> None:
    try:
        importlib.import_module("Foundation")
    except ImportError:
        raise PolicyError("Native Trash requires the macagent[trash] extra.") from None


def move_to_trash(path: Path) -> Path:
    try:
        foundation = importlib.import_module("Foundation")
        url = foundation.NSURL.fileURLWithPath_(str(path))
        manager = foundation.NSFileManager.defaultManager()
        ok, location, _error = manager.trashItemAtURL_resultingItemURL_error_(url, None, None)
        if ok and location is not None:
            return Path(location.path())
    except Exception:
        # Foundation errors can include the user's file paths.
        raise OSError("The native Trash call did not return a verified location.") from None
    raise OSError("macOS did not return a verified Trash location.")


class _BSDInfo(ctypes.Structure):
    # Public proc_bsdinfo ABI. Reserved fields are retained to preserve offsets.
    _fields_ = [
        ("flags", ctypes.c_uint32),
        ("status", ctypes.c_uint32),
        ("exit_status", ctypes.c_uint32),
        ("pid", ctypes.c_uint32),
        ("ppid", ctypes.c_uint32),
        ("uid", ctypes.c_uint32),
        ("gid", ctypes.c_uint32),
        ("ruid", ctypes.c_uint32),
        ("rgid", ctypes.c_uint32),
        ("saved_uid", ctypes.c_uint32),
        ("saved_gid", ctypes.c_uint32),
        ("reserved", ctypes.c_uint32),
        ("comm", ctypes.c_char * 16),
        ("name", ctypes.c_char * 32),
        ("files", ctypes.c_uint32),
        ("group", ctypes.c_uint32),
        ("jobc", ctypes.c_uint32),
        ("tty", ctypes.c_uint32),
        ("tty_group", ctypes.c_uint32),
        ("nice", ctypes.c_int32),
        ("start_seconds", ctypes.c_uint64),
        ("start_microseconds", ctypes.c_uint64),
    ]


@dataclass(frozen=True)
class Process:
    pid: int
    uid: int
    real_uid: int
    saved_uid: int
    started: tuple[int, int]
    group: int
    protected: bool
    executable: str


def process_info(pid: int) -> Process:
    try:
        lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        probe = lib.proc_pidinfo
        path_probe = lib.proc_pidpath
    except (AttributeError, OSError):
        raise PolicyError("macOS process identity is unavailable.") from None
    probe.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int)
    probe.restype = ctypes.c_int
    path_probe.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
    path_probe.restype = ctypes.c_int
    snapshot = _BSDInfo()
    size = ctypes.sizeof(snapshot)
    if probe(pid, _PROC_PIDTBSDINFO, 0, ctypes.byref(snapshot), size) != size:
        raise PolicyError("Could not verify process ownership and start time.")
    path = ctypes.create_string_buffer(4096)
    if path_probe(pid, path, len(path)) <= 0:
        raise PolicyError("Could not verify the process executable.")
    after = _BSDInfo()
    if probe(pid, _PROC_PIDTBSDINFO, 0, ctypes.byref(after), size) != size or (
        snapshot.start_seconds,
        snapshot.start_microseconds,
        snapshot.uid,
        snapshot.ruid,
        snapshot.saved_uid,
        snapshot.pid,
        snapshot.group,
        snapshot.flags,
        snapshot.ppid,
    ) != (
        after.start_seconds,
        after.start_microseconds,
        after.uid,
        after.ruid,
        after.saved_uid,
        after.pid,
        after.group,
        after.flags,
        after.ppid,
    ):
        raise PolicyError("The process changed while its identity was being checked.")
    return Process(
        int(after.pid),
        int(after.uid),
        int(after.ruid),
        int(after.saved_uid),
        (int(after.start_seconds), int(after.start_microseconds)),
        int(after.group),
        bool(after.flags & 0x2001 or after.status == 5 or after.ppid == 1),
        os.fsdecode(path.value),
    )


def terminate(expected: Process) -> bool:
    with closing(select.kqueue()) as queue:
        event = select.kevent(
            expected.pid,
            filter=select.KQ_FILTER_PROC,
            flags=select.KQ_EV_ADD | select.KQ_EV_ONESHOT,
            fflags=select.KQ_NOTE_EXIT,
        )
        queue.control([event], 0, 0)
        if process_info(expected.pid) != expected or queue.control(None, 1, 0):
            raise PolicyError("Process identity changed before signaling.")
        os.kill(expected.pid, signal.SIGTERM)
        return any(event.fflags & select.KQ_NOTE_EXIT for event in queue.control(None, 1, 2))


def conflict(error: OSError) -> bool:
    return error.errno in {errno.EEXIST, errno.ENOTEMPTY}
