"""Small Windows helpers: one-session-at-a-time lock, keep-awake, window lookup, folders, processes."""
from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess
import uuid
from ctypes import wintypes
from pathlib import Path

import psutil

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32")
_ole32 = ctypes.WinDLL("ole32")

_k32.CreateMutexW.restype = wintypes.HANDLE
_k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
_k32.OpenMutexW.restype = wintypes.HANDLE
_k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k32.CreateEventW.restype = wintypes.HANDLE
_k32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_k32.OpenEventW.restype = wintypes.HANDLE
_k32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k32.WaitForSingleObject.restype = wintypes.DWORD
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.SetEvent.argtypes = [wintypes.HANDLE]
_k32.ResetEvent.argtypes = [wintypes.HANDLE]
_k32.ReleaseMutex.argtypes = [wintypes.HANDLE]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.SetThreadExecutionState.restype = wintypes.DWORD
_k32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
_u32.FindWindowW.restype = wintypes.HWND
_u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
_shell32.SHGetKnownFolderPath.argtypes = [
    ctypes.c_char_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)
]
_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
_u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_u32.MonitorFromWindow.restype = wintypes.HANDLE
_u32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_u32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
_u32.IsWindowVisible.argtypes = [wintypes.HWND]
_u32.GetWindowThreadProcessId.restype = wintypes.DWORD
_u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                              wintypes.UINT]
_u32.SetForegroundWindow.argtypes = [wintypes.HWND]


def power_off(action: str) -> None:
    """Shuts down, hibernates or sleeps the computer ("shut down", "hibernate" or "sleep"). A shut down or a
    hibernation comes after a countdown of 30 seconds, so that there is a moment to cancel it (shutdown /a)."""
    if action not in ("shut down", "hibernate", "sleep"):
        return  # anything else must never shut the computer down
    if action == "sleep":
        subprocess.run(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"], check=False,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        return
    delay = 30
    subprocess.run(
        ["shutdown", "/" + {"shut down": "s", "hibernate": "h"}[action],
         "/t", str(delay), "/c", f"SmartRecord saved the recording. This computer will {action} in {delay} "
                                 "seconds (to cancel: shutdown /a)"],
        check=False, creationflags=subprocess.CREATE_NO_WINDOW,
    )


class _MonitorInfo(ctypes.Structure):  # MONITORINFO
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


_u32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]

WAIT_OBJECT_0, WAIT_ABANDONED = 0x0, 0x80
SYNCHRONIZE, EVENT_MODIFY_STATE = 0x00100000, 0x0002
_MUTEX_NAME = "Local\\SmartRecord.Session"
_STOP_EVENT_NAME = "Local\\SmartRecord.Stop"
FOLDERID_VIDEOS = "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}"
MONITOR_DEFAULTTONEAREST = 0x2  # the screen the window is on (most of it)
WM_CLOSE = 0x0010
HWND_TOPMOST, HWND_NOTOPMOST = wintypes.HWND(-1), wintypes.HWND(-2)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10


class SessionLock:
    """Allows one recording session at a time. A new session asks the running one to finish."""

    def __init__(self) -> None:
        self._mutex = _k32.CreateMutexW(None, False, _MUTEX_NAME)
        self._stop = _k32.CreateEventW(None, False, False, _STOP_EVENT_NAME)  # auto-reset
        self._owned = False

    def acquire(self, timeout_seconds: float) -> bool:
        if _k32.WaitForSingleObject(self._mutex, 0) in (WAIT_OBJECT_0, WAIT_ABANDONED):
            self._owned = True
        else:
            _k32.SetEvent(self._stop)
            waited = _k32.WaitForSingleObject(self._mutex, int(timeout_seconds * 1000))
            self._owned = waited in (WAIT_OBJECT_0, WAIT_ABANDONED)
        if self._owned:
            _k32.ResetEvent(self._stop)  # a stop request aimed at the previous session is not for us
        return self._owned

    def stop_requested(self) -> bool:
        return _k32.WaitForSingleObject(self._stop, 0) == WAIT_OBJECT_0

    def release(self) -> None:
        if self._owned:
            _k32.ReleaseMutex(self._mutex)
            self._owned = False
        for handle in (self._mutex, self._stop):
            if handle:
                _k32.CloseHandle(handle)
        self._mutex = self._stop = None


def session_running() -> bool:
    handle = _k32.OpenMutexW(SYNCHRONIZE, False, _MUTEX_NAME)
    if not handle:
        return False
    _k32.CloseHandle(handle)
    return True


def request_stop() -> bool:
    """Asks the running session (if any) to stop recording. Returns False if none is running."""
    handle = _k32.OpenEventW(EVENT_MODIFY_STATE, False, _STOP_EVENT_NAME)
    if not handle:
        return False
    _k32.SetEvent(handle)
    _k32.CloseHandle(handle)
    return True


def keep_awake(on: bool) -> None:
    """Prevents sleep and screen-off (and with it the screen saver/lock) while `on`."""
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2
    _k32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED if on else 0))


def window_exists(class_name: str) -> bool:
    return bool(_u32.FindWindowW(class_name, None))


def windows_of(pids: set[int]) -> list[int]:
    """The visible windows of these processes, the biggest first (a browser shows its page in the biggest one)."""
    found: list[int] = []

    def collect(hwnd, _param) -> bool:
        owner = wintypes.DWORD()
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value in pids and _u32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    _u32.EnumWindows(_WNDENUMPROC(collect), 0)

    def area(hwnd: int) -> int:
        left, top, right, bottom = window_rect(hwnd)
        return (right - left) * (bottom - top)

    return sorted(found, key=area, reverse=True)


def bring_to_front(pids: set[int]) -> bool:
    """Puts the biggest window of these processes above the other windows. False while they have no window yet.

    The window is raised above everything and then made a normal window again, so that Alt+Tab, the taskbar and the
    other windows keep working afterwards. Windows may refuse to make it the active window when the user is busy in
    another program; it is on top all the same."""
    windows = windows_of(pids)
    if not windows:
        return False
    hwnd = windows[0]
    keep = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
    _u32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, keep)
    _u32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, keep)
    _u32.SetForegroundWindow(hwnd)
    return True


def close_program(pid: int, wait_seconds: float = 8.0) -> None:
    """Closes a program SmartRecord started, with everything it started: first as the user would (a close request to
    its windows, which lets a browser leave the meeting properly), by force if it is still there after `wait_seconds`.
    Only this program's own processes are touched, never other programs of the same kind (the user's own Chrome)."""
    try:
        root = psutil.Process(pid)
        family = [root, *root.children(recursive=True)]
    except psutil.Error:
        return  # already gone
    for hwnd in windows_of({process.pid for process in family}):
        _u32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    _gone, alive = psutil.wait_procs(family, timeout=wait_seconds)
    for process in alive:
        with contextlib.suppress(psutil.Error):
            process.kill()
    psutil.wait_procs(alive, timeout=5)


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Left, top, right and bottom of the whole window on the screen: the title bar and the borders included."""
    rect = wintypes.RECT()
    _u32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def work_area(hwnd: int) -> tuple[int, int, int, int] | None:
    """Left, top, right and bottom of the desktop on the screen the window is on: that screen without the taskbar."""
    info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
    if not _u32.GetMonitorInfoW(_u32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST), ctypes.byref(info)):
        return None
    rect = info.rcWork
    return rect.left, rect.top, rect.right, rect.bottom


def videos_dir() -> Path:
    path = ctypes.c_wchar_p()
    guid = uuid.UUID(FOLDERID_VIDEOS).bytes_le
    if _shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(path)) == 0 and path.value:
        result = Path(path.value)
        _ole32.CoTaskMemFree(path)
        return result
    return Path.home() / "Videos"


def open_uri(uri: str) -> None:
    os.startfile(uri)  # noqa: S606 - opens the meeting link with its registered app/browser


def running(names: list[str] | set[str]) -> bool:
    wanted = {n.lower() for n in names}
    return any((p.info["name"] or "").lower() in wanted for p in psutil.process_iter(["name"]))


def close_apps(names: list[str]) -> None:
    for name in names:
        subprocess.run(
            ["taskkill", "/F", "/T", "/IM", name],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
