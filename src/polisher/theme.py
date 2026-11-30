"""Colour palettes and OS light/dark detection (no tkinter import)."""
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Palette:
    name: str
    bg: str          # window background
    panel: str       # text areas
    border: str      # 1px outlines and separators
    row: str         # hovered / selected row, secondary buttons
    fg: str          # primary text
    muted: str       # secondary text, hints
    accent: str      # selection bar, primary button
    accent_fg: str   # text on the accent colour
    accent_hover: str
    del_fg: str
    del_bg: str
    ins_fg: str
    ins_bg: str
    ok: str
    error: str
    select_bg: str   # text selection in editors
    sel: str         # selected menu row (accent-tinted)
    tile: str        # icon tiles, keycaps, secondary buttons
    subtle: str      # least important text (descriptions)


DARK = Palette(
    name="dark",
    bg="#1b1e25", panel="#22262f", border="#363c4a", row="#2b303c",
    fg="#e9ecf2", muted="#9aa3b3", accent="#7ea6ff", accent_fg="#0e1626",
    accent_hover="#9bbaff",
    del_fg="#ffb3bc", del_bg="#4b2731", ins_fg="#a8ebc0", ins_bg="#1f4231",
    ok="#7fdb9c", error="#ff8f8f", select_bg="#3d5683",
    sel="#28344f", tile="#2a303d", subtle="#7d8696",
)

LIGHT = Palette(
    name="light",
    bg="#ffffff", panel="#f7f8fa", border="#d8dce3", row="#eef1f6",
    fg="#1c2130", muted="#667085", accent="#3567e0", accent_fg="#ffffff",
    accent_hover="#2a56c4",
    del_fg="#a1203a", del_bg="#fde3e7", ins_fg="#136338", ins_bg="#d9f4e3",
    ok="#178a4a", error="#c8283c", select_bg="#c9d9ff",
    sel="#e8effe", tile="#eef1f6", subtle="#8a93a3",
)


def _run(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=1.5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def os_prefers_dark() -> bool | None:
    """True/False when the OS reports a preference, None when it is unknown."""
    try:
        if sys.platform == "win32":
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            )
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return value == 0
        if sys.platform == "darwin":
            # The key only exists in dark mode; a missing key means light.
            return _run(["defaults", "read", "-g", "AppleInterfaceStyle"]).lower() == "dark"
        scheme = _run(["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"])
        if "dark" in scheme:
            return True
        if "light" in scheme:
            return False
        gtk = _run(["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"])
        if gtk:
            return "dark" in gtk.lower()
    except Exception:
        pass
    return None


def palette(setting: str = "auto") -> Palette:
    setting = (setting or "auto").lower()
    if setting == "light":
        return LIGHT
    if setting == "dark":
        return DARK
    prefers = os_prefers_dark()
    return LIGHT if prefers is False else DARK
