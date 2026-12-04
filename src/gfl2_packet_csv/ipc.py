from __future__ import annotations

import json
import os
import stat
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from contextlib import contextmanager

from .atomic_output import atomic_output


_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def _plain(info, *, directory=False):
    if (getattr(info, "st_file_attributes", 0) & _REPARSE or
            not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)) or
            (not directory and info.st_nlink != 1)):
        raise OSError("unsafe IPC path")
    return info


def check_directory_chain(path: Path) -> None:
    """Reject existing linked ancestors without resolving them away."""
    path = Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise OSError("invalid IPC directory")
    for directory in reversed((path, *path.parents)):
        _plain(directory.lstat(), directory=True)


def check_ipc_file(path: Path, *, missing_ok=False):
    path = Path(path)
    check_directory_chain(path.parent)
    try:
        return _plain(path.lstat())
    except FileNotFoundError:
        if missing_ok:
            return None
        raise


def _validate_open_flags(flags: int) -> None:
    allowed = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_APPEND
    if flags & ~allowed or flags & (os.O_WRONLY | os.O_RDWR) == (os.O_WRONLY | os.O_RDWR):
        raise ValueError("unsupported IPC open flags")
    if flags & os.O_EXCL and not flags & os.O_CREAT:
        raise ValueError("exclusive IPC open requires creation")
    if flags & os.O_APPEND and not flags & (os.O_WRONLY | os.O_RDWR):
        raise ValueError("append requires write access")


def _windows_open_parameters(flags: int) -> tuple[int, int]:
    _validate_open_flags(flags)
    access = (0xC0000000 if flags & os.O_RDWR else
              0x40000000 if flags & os.O_WRONLY else 0x80000000)
    disposition = (1 if flags & os.O_EXCL else 4 if flags & os.O_CREAT else 3)
    return access, disposition  # CREATE_NEW / OPEN_ALWAYS / OPEN_EXISTING


def _open_windows_fd(path: Path, flags: int, *, share_delete: bool = False) -> int:
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class AttributeTagInfo(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

    access, disposition = _windows_open_parameters(flags)
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                   ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.GetFileType.argtypes = [wintypes.HANDLE]
    kernel.GetFileType.restype = wintypes.DWORD
    kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                    ctypes.c_void_p, wintypes.DWORD]
    kernel.GetFileInformationByHandleEx.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    # No FILE_SHARE_DELETE: a live lock must not be unlinked and recreated.
    # OPEN_REPARSE_POINT prevents following the final path component only.
    handle = kernel.CreateFileW(str(path), access, 7 if share_delete else 3, None, disposition,
                                0x00200000 | 0x80, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = AttributeTagInfo()
        if kernel.GetFileType(handle) != 1:  # FILE_TYPE_DISK
            raise OSError("unsafe IPC handle type")
        if not kernel.GetFileInformationByHandleEx(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if info.attributes & (_REPARSE | 0x10):  # reparse / directory
            raise OSError("unsafe IPC handle attributes")
        # Ownership transfers to the CRT descriptor only on success.
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | os.O_NOINHERIT | (flags & os.O_APPEND))
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    return fd


def _open_native_fd(path: Path, flags: int, *, share_delete: bool = False) -> int:
    if os.name == "nt":
        return _open_windows_fd(path, flags, share_delete=share_delete)
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) |
                   getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0), 0o600)


@contextmanager
def open_ipc_fd(path: Path, flags: int, *, share_delete: bool = False):
    """Non-destructive open, leaf no-follow and pre/post identity checks.

    Ancestor checks are not atomic; this does not establish a Windows ACL boundary.
    """
    path = Path(path)
    _validate_open_flags(flags)
    before = check_ipc_file(path, missing_ok=bool(flags & os.O_CREAT))
    if share_delete and (flags != os.O_RDONLY or not path.name.endswith(".control")):
        raise ValueError("delete sharing is only permitted for control readers")
    fd = (_open_native_fd(path, flags, share_delete=True) if share_delete
          else _open_native_fd(path, flags))
    try:
        opened = _plain(os.fstat(fd))
        current = check_ipc_file(path)
        if not os.path.samestat(opened, current) or (before is not None and not os.path.samestat(before, opened)):
            raise OSError("IPC file identity changed")
        yield fd
    finally:
        os.close(fd)


def validate_session_paths(event: Path, control: Path, lease: Path | None) -> None:
    """Restrict the elevated entry point to expected per-user IPC filenames."""
    root = ipc_root()
    event, control = Path(event), Path(control)
    match = re.fullmatch(r"([0-9a-f]{32})\.events\.jsonl", event.name)
    if (not match or event.parent != root or control != root / (match[1] + ".control")):
        raise OSError("invalid IPC session paths")
    if lease is None or lease.parent != root or not re.fullmatch(r"[0-9a-f]{32}\.owner\.lock", lease.name):
        raise OSError("invalid IPC owner lease")
    check_ipc_file(event)
    check_ipc_file(control, missing_ok=True)
    check_ipc_file(lease)


class IpcEventWriter:
    def __init__(self, event_path: Path, *, create: bool = True):
        self.event_path = Path(event_path)
        self._create = create
        check_directory_chain(self.event_path.parent)
        self._lock = threading.Lock()

    def emit(self, event_type: str, **payload: Any) -> None:
        record = {"type": event_type, **payload}
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._lock:
            with open_ipc_fd(self.event_path, os.O_WRONLY | os.O_APPEND | (os.O_CREAT if self._create else 0)) as fd:
                with os.fdopen(fd, "a", encoding="utf-8", newline="\n", closefd=False) as fp:
                    fp.write(line)
                    fp.flush()


def ipc_root() -> Path:
    base = Path(tempfile.gettempdir()) / "gfl2-packet-csv-ipc"
    check_directory_chain(base.parent)
    base.mkdir(mode=0o700, exist_ok=True)
    check_directory_chain(base)
    return base


def event_path_for(token: str) -> Path:
    return ipc_root() / f"{token}.events.jsonl"


def control_path_for(token: str) -> Path:
    return ipc_root() / f"{token}.control"


def prepare_event(path: Path) -> None:
    """Create an IPC file with the GUI token, never replace an existing file."""
    with open_ipc_fd(path, os.O_RDWR | os.O_CREAT | os.O_EXCL):
        pass


def ipc_error_label(exc: BaseException, operation: str) -> str:
    """Fixed operation and numeric OS codes only; never paths or error text."""
    if operation not in {"read", "write", "prepare", "launch"}:
        raise ValueError("invalid IPC operation")
    kind = type(exc).__name__
    if kind not in {"OSError", "PermissionError", "FileNotFoundError", "UnicodeDecodeError"}:
        kind = "OSError"
    codes = []
    for name in ("winerror", "errno"):
        value = getattr(exc, name, None)
        if type(value) is int and 0 <= value <= 99999:
            codes.append(f"{name}={value}")
    return f"[IPC 오류] {operation}: {kind}" + (" " + " ".join(codes) if codes else "")


def write_control(path: Path, command: str) -> None:
    path = Path(path)
    check_ipc_file(path, missing_ok=True)
    if command not in {"cancel", "terminate", "leave_game"}:
        raise ValueError("invalid IPC command")
    for attempt in range(5):
        check_ipc_file(path, missing_ok=True)
        try:
            with atomic_output(path) as tmp:
                tmp.write_text(command + "\n", encoding="utf-8")
            return
        except OSError as exc:
            # Windows may temporarily deny replacement while a reader or AV
            # has the destination open. Do not retry unrelated I/O failures.
            if getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 4:
                raise
            time.sleep(0.02 * (attempt + 1))


def read_events(path: Path, offset: int) -> tuple[int, list[dict[str, Any]]]:
    """Consume only newline-terminated records; byte offsets survive split UTF-8."""
    events = []
    with open_ipc_fd(path, os.O_RDONLY) as fd, os.fdopen(fd, "rb", closefd=False) as fp:
        fp.seek(offset)
        while line := fp.readline():
            if not line.endswith(b"\n"):
                break
            offset = fp.tell()
            try:
                record = json.loads(line.decode("utf-8"))
            except (UnicodeError, ValueError):
                continue
            if isinstance(record, dict):
                events.append(record)
    return offset, events


def read_control(path: Path) -> str:
    try:
        with open_ipc_fd(path, os.O_RDONLY, share_delete=True) as fd:
            raw = os.read(fd, 65)
        if len(raw) > 64:
            return ""
        command = raw.decode("utf-8").strip()
        return command if command in {"cancel", "terminate", "leave_game"} else ""
    except (OSError, UnicodeError):
        return ""


def cleanup_stale_ipc(*, max_age_seconds: float = 24 * 60 * 60) -> int:
    """Best-effort cleanup of abandoned per-session IPC files."""
    root = ipc_root()
    cutoff = time.time() - max(60.0, float(max_age_seconds))
    removed = 0
    for path in root.iterdir():
        if not re.fullmatch(r"[0-9a-f]{32}\.(?:events\.jsonl|control)", path.name):
            continue
        try:
            info = check_ipc_file(path)
            if info.st_mtime < cutoff and os.path.samestat(info, check_ipc_file(path)):
                path.unlink()
                removed += 1
        except (FileNotFoundError, PermissionError, OSError):
            continue
    return removed
