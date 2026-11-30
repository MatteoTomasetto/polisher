"""Make the bundled Inter font available to Tk, so the interface looks the same everywhere.

Tk can only use installed fonts, so each platform registers the files its own way:
Linux copies them to the user's font folder (fontconfig picks them up on start), Windows and
macOS register them for this process only. Call register() before creating the Tk root.
Everything is best effort: on failure the interface falls back to a system font.
"""
from __future__ import annotations

import os
import shutil
import sys
from importlib import resources
from pathlib import Path

FILES = ("Inter-Regular.ttf", "Inter-SemiBold.ttf")
FAMILY, HEADING_FAMILY = "Inter", "Inter SemiBold"


def _bundled() -> list[Path]:
    root = resources.files("polisher").joinpath("assets/fonts")
    paths = []
    for name in FILES:
        with resources.as_file(root.joinpath(name)) as path:
            paths.append(Path(path))
    return paths


def _linux(paths: list[Path]) -> None:
    data = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    target = data / "fonts" / "polisher"
    target.mkdir(parents=True, exist_ok=True)
    for path in paths:
        dest = target / path.name
        if not dest.exists() or dest.stat().st_size != path.stat().st_size:
            shutil.copyfile(path, dest)


def _windows(paths: list[Path]) -> None:
    import ctypes

    fr_private = 0x10
    for path in paths:
        ctypes.windll.gdi32.AddFontResourceExW(str(path), fr_private, 0)


def _macos(paths: list[Path]) -> None:
    import ctypes

    cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ct = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreText.framework/CoreText")
    cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
    cf.CFURLCreateFromFileSystemRepresentation.argtypes = [
        ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool]
    ct.CTFontManagerRegisterFontsForURL.restype = ctypes.c_bool
    ct.CTFontManagerRegisterFontsForURL.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
    for path in paths:
        raw = os.fsencode(path)
        url = cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), False)
        if url:
            ct.CTFontManagerRegisterFontsForURL(url, 1, None)  # 1 = this process only


def register() -> None:
    try:
        paths = _bundled()
        if sys.platform == "win32":
            _windows(paths)
        elif sys.platform == "darwin":
            _macos(paths)
        else:
            _linux(paths)
    except Exception:
        pass
