# PyInstaller spec for standalone builds on Windows, macOS and Linux.
# Build from the repository root:  pyinstaller packaging/polisher.spec --noconfirm
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
ICONS = ROOT / "packaging" / "icons"
sys.path.insert(0, str(ROOT / "src"))
from polisher import __version__  # noqa: E402

# pynput and pystray pick their platform back-end at runtime with importlib, so PyInstaller
# cannot see them. collect_submodules() is not enough either: it silently skips modules that
# fail to import at build time (e.g. the X11 back-ends on a CI runner without a display).
if sys.platform == "win32":
    backends = ["pynput.keyboard._win32", "pynput.mouse._win32", "pynput._util.win32",
                "pynput._util.win32_vks", "pystray._win32"]
elif sys.platform == "darwin":
    backends = ["pynput.keyboard._darwin", "pynput.mouse._darwin", "pynput._util.darwin",
                "pynput._util.darwin_vks", "pystray._darwin"]
else:
    backends = ["pynput.keyboard._xorg", "pynput.mouse._xorg", "pynput._util.xorg",
                "pynput._util.xorg_keysyms", "pystray._xorg", "pystray._appindicator",
                "pystray._gtk"] + collect_submodules("Xlib")
hidden = backends + ["polisher.ui", "polisher.tray", "polisher.app"]
datas = collect_data_files("polisher") + collect_data_files("anthropic")

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    hiddenimports=hidden,
    excludes=["pytest", "ruff"],
)
pyz = PYZ(a.pure)

icon = None
if sys.platform == "win32":
    icon = str(ICONS / "polisher.ico")
elif sys.platform == "darwin":
    icon = str(ICONS / "polisher.icns")

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Polisher" if sys.platform != "linux" else "polisher",
    console=sys.platform == "linux",  # Windows/macOS: no terminal window
    icon=icon,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Polisher", upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="Polisher.app",
        icon=icon,
        bundle_identifier="io.github.polisher",
        version=__version__,
        info_plist={
            "LSUIElement": True,  # menu-bar app: no Dock icon
            "NSHighResolutionCapable": True,
            "NSAppleEventsUsageDescription":
                "Polisher asks System Events which app is in front, to return the edited "
                "text to it and to apply per-app settings.",
        },
    )
