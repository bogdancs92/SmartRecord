"""The icon in the notification area (next to the clock) while SmartRecord runs a recording session.

It looks like a "record" button on a dark square: a red dot while recording, a hollow amber ring while SmartRecord
only waits for sound. Resting the mouse on it says what is happening; a double click opens the SmartRecord window,
where "Stop recording" is. Plain ctypes, no extra package.

The SmartRecord window wears the same icon, in a third colour for the time when nothing is recorded: a green dot
(smartrecord.ico is that one), then amber and red like this one while a session runs (see `set_window_icon`).

The icon is a bonus: whatever goes wrong here, the session goes on without it (see `start`).
"""
from __future__ import annotations

import ctypes
import logging
import math
import re
import subprocess
import threading
import time
from ctypes import wintypes

log = logging.getLogger(__name__)

WAITING, RECORDING, SAVING, IDLE = "waiting", "recording", "saving", "idle"  # IDLE: no session; only the window shows it
BACKGROUND, RED, AMBER, GREEN = (27, 36, 51), (229, 56, 59), (255, 176, 32), (46, 204, 113)
# What each status a session writes (status.json, see session.py) shows; any other one ("finished") shows IDLE.
STATUS_KINDS = {"waiting": WAITING, "in meeting, waiting for sound": WAITING, "recording": RECORDING,
                "saving": SAVING}
HINT_OPEN = "Double-click to open the window"
REFRESH_MS = 15_000  # the hint shows the minutes recorded so far: refreshed this often (and the icon re-added)
WINDOW_TITLE = re.compile(r"SmartRecord \d+(\.\d+)*")  # the window's title, see App.__init__ in gui.py
WINDOW_CLASS = "TkTopLevel"  # what tkinter calls the window of a root window

# Windows constants
WM_DESTROY, WM_CLOSE, WM_TIMER, WM_LBUTTONDBLCLK, WM_APP = 0x0002, 0x0010, 0x0113, 0x0203, 0x8000
WM_TRAY, WM_REFRESH = WM_APP + 1, WM_APP + 2  # WM_TRAY: what the icon sends us; WM_REFRESH: what we send ourselves
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
SM_CXSMICON, SW_RESTORE, ASFW_ANY = 49, 9, 0xFFFFFFFF
SM_CXICON, WM_GETICON, WM_SETICON, ICON_SMALL, ICON_BIG = 11, 0x007F, 0x0080, 0, 1  # the icons of a window
ICON_ID, TIMER_ID = 1, 1

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT), ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON), ("szTip", ctypes.c_wchar * 128),
        ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD), ("szInfo", ctypes.c_wchar * 256),
        ("uTimeoutOrVersion", wintypes.UINT), ("szInfoTitle", ctypes.c_wchar * 64), ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", ctypes.c_ubyte * 16), ("hBalloonIcon", wintypes.HICON),
    ]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]


_u32 = ctypes.WinDLL("user32", use_last_error=True)
_g32 = ctypes.WinDLL("gdi32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_sh32 = ctypes.WinDLL("shell32", use_last_error=True)

_u32.RegisterClassExW.restype = wintypes.ATOM
_u32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
_u32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
_u32.CreateWindowExW.restype = wintypes.HWND
_u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
_u32.DefWindowProcW.restype = LRESULT
_u32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u32.DestroyWindow.argtypes = [wintypes.HWND]
_u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u32.PostQuitMessage.argtypes = [ctypes.c_int]
_u32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
_u32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
_u32.DispatchMessageW.restype = LRESULT
_u32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
_u32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, wintypes.LPVOID]
_u32.RegisterWindowMessageW.restype = wintypes.UINT
_u32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
_u32.CreateIconIndirect.restype = wintypes.HICON
_u32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
_u32.DestroyIcon.argtypes = [wintypes.HICON]
_u32.GetSystemMetrics.argtypes = [ctypes.c_int]
_u32.SendMessageW.restype = LRESULT
_u32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
_u32.FindWindowExW.restype = wintypes.HWND
_u32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_u32.IsIconic.argtypes = [wintypes.HWND]
_u32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_u32.SetForegroundWindow.argtypes = [wintypes.HWND]
_u32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
_g32.CreateBitmap.restype = wintypes.HBITMAP
_g32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, wintypes.LPCVOID]
_g32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_k32.GetModuleHandleW.restype = wintypes.HMODULE
_k32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
_sh32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]


# -- what the icon looks like and says -------------------------------------------------------------------------

def _coverage(distance: float) -> float:
    """Anti-aliasing: how much of a pixel lies inside a shape, from its signed distance in pixels."""
    return min(1.0, max(0.0, 0.5 - distance))


def render(kind: str, size: int) -> bytes:
    """The icon as size x size pixels of 4 bytes (blue, green, red, alpha), top row first: a green dot (IDLE), a red
    dot (RECORDING) or an amber ring (WAITING, SAVING) on a dark rounded square."""
    centre, half, corner = size / 2, size * 0.47, size * 0.20  # dark rounded square with a small margin
    dot, stroke = size * 0.30, max(1.6, size * 0.11)
    glyph = {IDLE: GREEN, RECORDING: RED}.get(kind, AMBER)
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            px, py = x + 0.5 - centre, y + 0.5 - centre
            qx, qy = abs(px) - (half - corner), abs(py) - (half - corner)
            square = math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - corner
            distance = math.hypot(px, py)
            if kind in (IDLE, RECORDING):  # a solid dot...
                paint = _coverage(distance - dot)
            else:  # ...or a hollow ring of the same size
                paint = _coverage(abs(distance - (dot - stroke / 2)) - stroke / 2)
            red, green, blue = (round(back * (1 - paint) + front * paint) for back, front in zip(BACKGROUND, glyph))
            pixels += bytes((blue, green, red, round(_coverage(square) * 255)))
    return bytes(pixels)


def _icon_size() -> int:
    """Pixels of a notification-area icon on this display: 16 at 100 %, 20 at 125 %, 24 at 150 %, 32 at 200 %."""
    try:
        # A thread of a program that is not DPI aware is told "16" on every display, and Windows then stretches
        # the icon. Only the thread that makes the icon (this one) is made DPI aware.
        _u32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        _u32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        _u32.GetDpiForSystem.restype = wintypes.UINT
        _u32.GetSystemMetricsForDpi.argtypes = [ctypes.c_int, wintypes.UINT]
        _u32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor aware (v2)
        size = _u32.GetSystemMetricsForDpi(SM_CXSMICON, _u32.GetDpiForSystem())
    except (AttributeError, OSError):  # Windows older than 10 version 1607
        size = 0
    return size if 16 <= size <= 64 else (_u32.GetSystemMetrics(SM_CXSMICON) or 16)


def _make_icon(kind: str, size: int):
    colour = _g32.CreateBitmap(size, size, 1, 32, render(kind, size))
    mask = _g32.CreateBitmap(size, size, 1, 1, bytes(((size + 15) // 16) * 2 * size))  # all 0: the alpha rules
    icon = _u32.CreateIconIndirect(ctypes.byref(ICONINFO(True, 0, 0, mask, colour)))
    error = ctypes.get_last_error()
    _g32.DeleteObject(colour)
    _g32.DeleteObject(mask)
    if not icon:
        raise ctypes.WinError(error)
    return icon


_window_icons: dict[tuple[str, int], int] = {}  # made when first needed, kept until the program ends


def set_window_icon(window: int, kind: str) -> None:
    """Gives the window `window` (a handle) the icon of `kind` (IDLE, WAITING, SAVING or RECORDING): in its title bar, in
    the taskbar and in Alt+Tab. Call it from the thread of that window, as often as you like. Never raises."""
    try:
        for which, metric in ((ICON_SMALL, SM_CXSMICON), (ICON_BIG, SM_CXICON)):
            size = _u32.GetSystemMetrics(metric) or 32  # the sizes of this display, as this program sees it
            icon = _window_icons.get((kind, size))
            if icon is None:
                icon = _window_icons[kind, size] = _make_icon(kind, size)
            current = _u32.SendMessageW(window, WM_GETICON, which, 0)
            if (current & 0xFFFFFFFF) != (icon & 0xFFFFFFFF):  # not this one yet (or the window put its own back)
                _u32.SendMessageW(window, WM_SETICON, which, icon)
    except Exception:  # noqa: BLE001 - the icon is cosmetic
        log.debug("Could not change the icon of the window", exc_info=True)


def _elapsed(seconds: float) -> str:
    minutes = int(max(seconds, 0) // 60)
    if minutes < 1:
        return "under 1 min"
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d} min"


def tooltip(kind: str, title: str, since: float, now: float) -> str:
    """The hint shown when the mouse rests on the icon (Windows keeps at most 127 characters of it)."""
    name = title if len(title) <= 40 else title[:39] + "…"
    if kind == RECORDING:
        lines = ["SmartRecord - recording in progress", f"{name} - {_elapsed(now - since)}"]
    elif kind == SAVING:
        lines = ["SmartRecord - saving the recording", name]
    else:
        lines = ["SmartRecord - waiting for sound", name]
    return "\n".join([*lines, HINT_OPEN])[:127]


# -- the double click: show the window --------------------------------------------------------------------------

_window_process: subprocess.Popen | None = None


def find_window() -> int | None:
    """The SmartRecord window, if it is open (whoever started it)."""
    hwnd, title = None, ctypes.create_unicode_buffer(256)
    while True:
        hwnd = _u32.FindWindowExW(None, hwnd, WINDOW_CLASS, None)
        if not hwnd:
            return None
        _u32.GetWindowTextW(hwnd, title, len(title))
        if WINDOW_TITLE.fullmatch(title.value):
            return hwnd


def open_window() -> None:
    """Brings the SmartRecord window to the front, or opens it."""
    global _window_process  # noqa: PLW0603
    hwnd = find_window()
    if hwnd:
        if _u32.IsIconic(hwnd):
            _u32.ShowWindow(hwnd, SW_RESTORE)
        _u32.SetForegroundWindow(hwnd)
        return
    if _window_process is not None and _window_process.poll() is None:
        return  # started a moment ago and still opening: a second double click must not open another one
    from . import scheduler

    _u32.AllowSetForegroundWindow(ASFW_ANY)  # so that the new window can come to the front
    _window_process = scheduler.launch()


# -- the icon ----------------------------------------------------------------------------------------------------

class TrayIcon:
    """The icon, run by its own thread: a window belongs to the thread that made it, and the icon needs one."""

    def __init__(self, title: str) -> None:
        self.title = title
        self._lock = threading.Lock()
        self._kind, self._since = WAITING, time.time()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="tray-icon", daemon=True)
        self._proc = WNDPROC(self._wndproc)  # kept: Windows calls it, and it must not be garbage collected
        self._hwnd: int | None = None
        self._icons: dict[str, int] = {}
        self._class_name = f"SmartRecordTray{id(self):x}"
        self._class_registered = False
        self._taskbar_created = -1  # the message Windows broadcasts when the taskbar is (re)created
        self._added = False
        self._shown: tuple[str, str] | None = None

    # called from the session's thread
    def start(self, timeout: float = 3.0) -> bool:
        self._thread.start()
        return self._ready.wait(timeout) and self._hwnd is not None

    def show(self, kind: str, since: float | None = None) -> None:
        """Changes the state shown (WAITING, RECORDING or SAVING). Never raises."""
        try:
            with self._lock:
                self._kind, self._since = kind, time.time() if since is None else since
            if self._hwnd:
                _u32.PostMessageW(self._hwnd, WM_REFRESH, 0, 0)
        except Exception:  # noqa: BLE001 - the icon is optional
            log.debug("Could not update the notification-area icon", exc_info=True)

    def close(self) -> None:
        """Removes the icon. Can be called more than once."""
        try:
            if self._hwnd:
                _u32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
            if self._thread.is_alive():
                self._thread.join(timeout=3)
        except Exception:  # noqa: BLE001
            log.debug("Could not remove the notification-area icon", exc_info=True)

    # everything below runs in the icon's own thread
    def _run(self) -> None:
        try:
            self._create()
        except Exception:  # noqa: BLE001 - see the module docstring
            log.warning("Could not create the notification-area icon", exc_info=True)
            self._cleanup()
            self._ready.set()
            return
        self._ready.set()
        message = wintypes.MSG()
        while _u32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            _u32.TranslateMessage(ctypes.byref(message))
            _u32.DispatchMessageW(ctypes.byref(message))
        self._cleanup()

    def _create(self) -> None:
        size = _icon_size()
        red, amber = _make_icon(RECORDING, size), _make_icon(WAITING, size)
        self._icons = {RECORDING: red, WAITING: amber, SAVING: amber}
        self._taskbar_created = _u32.RegisterWindowMessageW("TaskbarCreated")
        instance = _k32.GetModuleHandleW(None)
        window_class = WNDCLASSEXW()
        window_class.cbSize = ctypes.sizeof(WNDCLASSEXW)
        window_class.lpfnWndProc = self._proc
        window_class.hInstance = instance
        window_class.lpszClassName = self._class_name
        if not _u32.RegisterClassExW(ctypes.byref(window_class)):
            raise ctypes.WinError(ctypes.get_last_error())
        self._class_registered = True
        # An ordinary window that is never shown (a message-only window would miss "TaskbarCreated").
        hwnd = _u32.CreateWindowExW(0, self._class_name, "SmartRecord", 0, 0, 0, 0, 0, None, None, instance, None)
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self._hwnd = hwnd
        _u32.SetTimer(hwnd, TIMER_ID, REFRESH_MS, None)
        self._refresh()

    def _cleanup(self) -> None:
        if self._hwnd:
            _u32.DestroyWindow(self._hwnd)  # WM_DESTROY removes the icon
        if self._class_registered:
            _u32.UnregisterClassW(self._class_name, _k32.GetModuleHandleW(None))
            self._class_registered = False
        for icon in set(self._icons.values()):
            _u32.DestroyIcon(icon)
        self._icons, self._hwnd = {}, None

    def _wndproc(self, hwnd, message, wparam, lparam) -> int:
        try:
            if message == WM_TRAY:
                if lparam == WM_LBUTTONDBLCLK:
                    open_window()
                return 0
            if message in (WM_REFRESH, WM_TIMER):
                self._refresh()
                return 0
            if message == self._taskbar_created:  # Windows Explorer restarted: its icons are gone
                self._added = False
                self._refresh()
                return 0
            if message == WM_CLOSE:
                _u32.DestroyWindow(hwnd)
                return 0
            if message == WM_DESTROY:
                if self._added:
                    self._notify(NIM_DELETE)
                    self._added = False
                self._hwnd = None  # the window is gone: nothing to post to or to destroy again
                _u32.PostQuitMessage(0)
                return 0
        except Exception:  # noqa: BLE001 - an error here must not leave the window without an answer
            log.warning("Error in the notification-area icon", exc_info=True)
        return _u32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _state(self) -> tuple[str, float]:
        with self._lock:
            return self._kind, self._since

    def _notify(self, command: int, kind: str = WAITING, text: str = "") -> bool:
        data = NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        data.hWnd = self._hwnd
        data.uID = ICON_ID
        if command != NIM_DELETE:
            data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            data.uCallbackMessage = WM_TRAY
            data.hIcon = self._icons[kind]
            data.szTip = text
        return bool(_sh32.Shell_NotifyIconW(command, ctypes.byref(data)))

    def _refresh(self) -> None:
        """Makes the icon and its hint match the state. Also adds the icon if it is not there (the taskbar may
        not have been ready yet): the timer tries again."""
        kind, since = self._state()
        text = tooltip(kind, self.title, since, time.time())
        if self._added and self._shown == (kind, text):
            return
        # Change the icon if it is there; add it if it is not; and if adding fails because it is there after
        # all (we only thought it was lost), change it.
        done = ((self._added and self._notify(NIM_MODIFY, kind, text)) or self._notify(NIM_ADD, kind, text)
                or self._notify(NIM_MODIFY, kind, text))
        changed = self._shown is None or self._shown[0] != kind
        self._added = bool(done)
        self._shown = (kind, text) if done else None
        if done and changed:
            log.info("Notification-area icon: %s", kind)


class _NoIcon:
    """Stands in for the icon when it is switched off or could not be made."""

    def show(self, kind: str, since: float | None = None) -> None:
        pass

    def close(self) -> None:
        pass


NO_ICON = _NoIcon()


def start(title: str, enabled: bool = True) -> TrayIcon | _NoIcon:
    """Shows the icon for the session `title`. The result has show() and close(), safe to call whatever happens:
    when the icon is switched off (`tray_icon` setting) or cannot be made, they do nothing."""
    if not enabled:
        return NO_ICON
    icon = None
    try:
        icon = TrayIcon(title)
        if icon.start():
            return icon
        log.warning("The notification-area icon did not start; going on without it")
    except Exception:  # noqa: BLE001 - the icon is optional: it must never stop a recording
        log.warning("Could not show the notification-area icon", exc_info=True)
    if icon is not None:
        icon.close()
    return NO_ICON
