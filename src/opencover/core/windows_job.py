"""Keep a desktop worker and the model processes it spawns in one Windows job."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

# Imported only when running on Windows. A job is anonymous and owns just the
# QProcess started by this manager and its future descendants.
kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_create = kernel.CreateJobObjectW
_create.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
_create.restype = wintypes.HANDLE
_open = kernel.OpenProcess
_open.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_open.restype = wintypes.HANDLE
_assign = kernel.AssignProcessToJobObject
_assign.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
_assign.restype = wintypes.BOOL
_close = kernel.CloseHandle
_close.argtypes = [wintypes.HANDLE]
_close.restype = wintypes.BOOL
_terminate = kernel.TerminateJobObject
_terminate.argtypes = [wintypes.HANDLE, wintypes.UINT]
_terminate.restype = wintypes.BOOL

PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001


class WorkerTree:
    def __init__(self):
        self.handle = None

    def attach(self, pid: int) -> bool:
        process = _open(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not process:
            return False
        try:
            handle = _create(None, None)
            if not handle:
                return False
            if not _assign(handle, process):
                _close(handle)
                return False
            self.handle = handle
            return True
        finally:
            _close(process)

    def cancel(self) -> bool:
        return bool(self.handle and _terminate(self.handle, 1))

    def close(self, *args) -> None:
        if self.handle:
            _close(self.handle)
            self.handle = None
