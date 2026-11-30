"""Read the current selection and write the result back, by simulating Copy / Paste.

X11, Windows and macOS: pynput sends Ctrl/Cmd+C and Ctrl/Cmd+V.
Wayland: applications cannot inject keys into other windows through X11, so wtype (wlroots
compositors such as Sway/Hyprland) or ydotool (any compositor, needs ydotoold) is used when
installed. Without them the selection is read from the PRIMARY selection (what is
highlighted) and the result is left on the clipboard for the user to paste.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import uuid

import pyperclip


class ClipboardError(Exception):
    pass


class PasteUnavailable(ClipboardError):
    """The paste keystroke cannot be simulated here; the text is on the clipboard."""


_controller = None

# Linux input event codes, for ydotool.
_EV_CTRL, _EV_KEYS = 29, {"c": 46, "v": 47}


def is_wayland() -> bool:
    return sys.platform.startswith("linux") and (
        os.environ.get("XDG_SESSION_TYPE") == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))
    )


def _kb():
    global _controller
    if _controller is None:
        from pynput.keyboard import Controller

        _controller = Controller()
    return _controller


def _wayland_combo(char: str) -> bool:
    """Ctrl+char through a Wayland-capable tool. Returns False if none worked."""
    try:
        if shutil.which("wtype"):
            done = subprocess.run(["wtype", "-M", "ctrl", char, "-m", "ctrl"],
                                  capture_output=True, timeout=2)
            if done.returncode == 0:
                return True
        if shutil.which("ydotool"):
            code = _EV_KEYS[char]
            done = subprocess.run(
                ["ydotool", "key", f"{_EV_CTRL}:1", f"{code}:1", f"{code}:0", f"{_EV_CTRL}:0"],
                capture_output=True, timeout=2,
            )
            if done.returncode == 0:
                return True
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def _combo(char: str) -> bool:
    """Press Ctrl+char (Cmd+char on macOS). Returns False if no method is available."""
    if is_wayland() and _wayland_combo(char):
        return True
    if is_wayland() and not os.environ.get("DISPLAY"):
        return False  # no XWayland either: pynput cannot work
    try:
        from pynput.keyboard import Key

        kb = _kb()
        with kb.pressed(Key.cmd if sys.platform == "darwin" else Key.ctrl):
            kb.press(char)
            kb.release(char)
        # On Wayland this only reaches XWayland windows, so it is not proof of success.
        return not is_wayland()
    except Exception:
        return False


def read() -> str:
    try:
        return pyperclip.paste() or ""
    except pyperclip.PyperclipException:
        return ""


def write(text: str) -> None:
    try:
        pyperclip.copy(text)
    except pyperclip.PyperclipException as exc:
        raise ClipboardError(
            "No clipboard backend found. On Linux install xclip (X11) or wl-clipboard (Wayland)."
        ) from exc


def read_primary() -> str:
    """The highlighted text (X11/Wayland PRIMARY selection), without pressing Copy."""
    commands = [["wl-paste", "--primary", "--no-newline"]] if is_wayland() else []
    commands += [["xclip", "-o", "-selection", "primary"], ["xsel", "--primary", "--output"]]
    for cmd in commands:
        if shutil.which(cmd[0]):
            try:
                done = subprocess.run(cmd, capture_output=True, text=True, timeout=1.5)
                if done.returncode == 0 and done.stdout.strip():
                    return done.stdout
            except (OSError, subprocess.SubprocessError):
                continue
    return ""


def copy_selection(timeout: float = 0.9) -> str:
    """Press Copy and return what was selected ('' if nothing changed)."""
    sentinel = f"__polisher_{uuid.uuid4().hex}__"
    write(sentinel)
    pressed = _combo("c")
    deadline = time.monotonic() + (timeout if pressed or not is_wayland() else 0.3)
    while time.monotonic() < deadline:
        time.sleep(0.02)
        current = read()
        if current != sentinel:
            return current
    if is_wayland():
        return read_primary()
    return ""


def paste_text(text: str, settle: float = 0.25) -> None:
    write(text)
    time.sleep(0.04)
    if not _combo("v"):
        raise PasteUnavailable("Cannot send the paste shortcut here.")
    time.sleep(settle)  # let the app read the clipboard before we restore it
