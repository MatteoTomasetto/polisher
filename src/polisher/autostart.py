"""Start Polisher automatically at login, per user, on Linux, Windows and macOS.

Linux:   an XDG autostart entry (~/.config/autostart/polisher.desktop).
Windows: a value under HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run (no admin rights).
macOS:   a LaunchAgent (~/Library/LaunchAgents/io.github.polisher.plist).
"""
from __future__ import annotations

import os
import plistlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

_WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_WIN_VALUE = "Polisher"
_MAC_LABEL = "io.github.polisher"


def _platform() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux") or "bsd" in sys.platform:
        return "linux"
    return "other"


def command() -> list[str]:
    """The command that starts the background app, as an argument list."""
    if getattr(sys, "frozen", False):  # standalone build (PyInstaller)
        return [sys.executable, "run"]
    if _platform() == "windows":
        # polisherw is the GUI entry point: it starts without opening a console window.
        exe = shutil.which("polisherw") or shutil.which("polisher")
        if exe:
            return [exe, "run"]
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        return [str(pythonw if pythonw.exists() else sys.executable), "-m", "polisher", "run"]
    exe = shutil.which("polisher")
    return [exe, "run"] if exe else [sys.executable, "-m", "polisher", "run"]


# -- Linux -------------------------------------------------------------------------------

def desktop_file() -> Path:
    override = os.environ.get("POLISHER_HOME")
    if override:
        config_home = Path(override).expanduser() / "config"
    else:
        config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")).expanduser()
    return config_home / "autostart" / "polisher.desktop"


def _linux_install() -> str:
    target = desktop_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        "Name=Polisher\n"
        "Comment=Polish, rephrase and translate selected text with an LLM\n"
        f"Exec={shlex.join(command())}\n"
        "Icon=polisher\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
        "StartupNotify=false\n"
    )
    target.write_text(content, encoding="utf-8")
    target.chmod(0o644)
    return str(target)


# -- macOS -------------------------------------------------------------------------------

def launch_agent() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{_MAC_LABEL}.plist"


def _mac_install() -> str:
    target = launch_agent()
    target.parent.mkdir(parents=True, exist_ok=True)
    plist = {
        "Label": _MAC_LABEL,
        "ProgramArguments": command(),
        "RunAtLoad": True,
        "KeepAlive": False,
        "ProcessType": "Interactive",
        "StandardErrorPath": str(Path.home() / "Library" / "Logs" / "polisher.log"),
    }
    with open(target, "wb") as fh:
        plistlib.dump(plist, fh)
    return str(target)


# -- Windows -----------------------------------------------------------------------------

def _winreg():
    import winreg

    return winreg


def _win_install() -> str:
    winreg = _winreg()
    value = subprocess.list2cmdline(command())
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY) as key:
        winreg.SetValueEx(key, _WIN_VALUE, 0, winreg.REG_SZ, value)
    return f"HKCU\\{_WIN_RUN_KEY}\\{_WIN_VALUE}"


def _win_get() -> str | None:
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY) as key:
            return winreg.QueryValueEx(key, _WIN_VALUE)[0]
    except OSError:
        return None


def _win_remove() -> bool:
    winreg = _winreg()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _WIN_VALUE)
        return True
    except OSError:
        return False


# -- public API --------------------------------------------------------------------------

def install() -> str:
    """Enable start at login. Returns where the entry was written."""
    plat = _platform()
    if plat == "linux":
        return _linux_install()
    if plat == "macos":
        return _mac_install()
    if plat == "windows":
        return _win_install()
    raise RuntimeError(f"Automatic startup is not supported on {sys.platform}.")


def remove() -> bool:
    plat = _platform()
    if plat == "windows":
        return _win_remove()
    target = launch_agent() if plat == "macos" else desktop_file()
    if target.exists():
        target.unlink()
        return True
    return False


def is_installed() -> bool:
    plat = _platform()
    if plat == "windows":
        return _win_get() is not None
    if plat == "macos":
        return launch_agent().is_file()
    return desktop_file().is_file()


def location() -> str:
    plat = _platform()
    if plat == "windows":
        return f"HKCU\\{_WIN_RUN_KEY}\\{_WIN_VALUE}"
    return str(launch_agent() if plat == "macos" else desktop_file())
