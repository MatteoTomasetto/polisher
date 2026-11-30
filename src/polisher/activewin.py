"""Find out which app/window is in the foreground (used for per-app profiles)."""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class WindowInfo:
    app: str = ""
    title: str = ""
    window_id: str = ""


def _run(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=1.5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _windows() -> WindowInfo:
    import ctypes
    from ctypes import wintypes

    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return WindowInfo()
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    app = ""
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if handle:
        size = wintypes.DWORD(1024)
        path = ctypes.create_unicode_buffer(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            app = os.path.basename(path.value)
        kernel32.CloseHandle(handle)
    return WindowInfo(app=app, title=buf.value, window_id=str(hwnd))


_MAC_SCRIPT = """
tell application "System Events"
    set p to first application process whose frontmost is true
    set appName to name of p
    set winName to ""
    try
        set winName to name of front window of p
    end try
end tell
return appName & linefeed & winName
"""


def _mac() -> WindowInfo:
    # One osascript launch (they cost ~100 ms each) for both the app and the window title.
    app, _, title = _run(["osascript", "-e", _MAC_SCRIPT]).partition("\n")
    return WindowInfo(app=app.strip(), title=title.strip())


def parse_xdotool(output: str) -> WindowInfo:
    """Parse `xdotool getactivewindow getwindowgeometry --shell getwindowpid getwindowname`."""
    window_id, pid, title = "", "", ""
    rest: list[str] = []
    for line in output.splitlines():
        if line.startswith("WINDOW="):
            window_id = line.split("=", 1)[1]
        elif "=" in line and line.split("=", 1)[0] in ("X", "Y", "WIDTH", "HEIGHT", "SCREEN"):
            continue
        else:
            rest.append(line)
    if rest and rest[0].strip().isdigit():
        pid = rest.pop(0).strip()
    title = "\n".join(rest).strip()
    app = ""
    if pid:
        try:
            with open(f"/proc/{pid}/comm", encoding="utf-8") as fh:
                app = fh.read().strip()
        except OSError:
            pass
    return WindowInfo(app=app, title=title, window_id=window_id)


def _linux() -> WindowInfo:
    # Needs xdotool (X11). On Wayland this returns an empty WindowInfo.
    # One process for id, pid and title (this runs on every hotkey press).
    out = _run(["xdotool", "getactivewindow", "getwindowgeometry", "--shell",
                "getwindowpid", "getwindowname"])
    return parse_xdotool(out) if out else WindowInfo()


def get_active_window() -> WindowInfo:
    try:
        if sys.platform == "win32":
            return _windows()
        if sys.platform == "darwin":
            return _mac()
        return _linux()
    except Exception:
        return WindowInfo()


def reactivate(window: WindowInfo) -> None:
    """Bring the original target application back before simulating Ctrl/Cmd+V."""
    if sys.platform.startswith("linux") and window.window_id:
        _run(["xdotool", "windowactivate", "--sync", window.window_id])
    elif sys.platform == "win32" and window.window_id:
        try:
            import ctypes
            ctypes.windll.user32.SetForegroundWindow(int(window.window_id))
        except (ValueError, OSError):
            pass
    elif sys.platform == "darwin" and window.app:
        name = window.app.replace("\\", "\\\\").replace('"', '\\"')
        _run(["osascript", "-e", f'tell application "{name}" to activate'])
