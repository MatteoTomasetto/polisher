"""System tray (Windows, Linux) / menu bar (macOS) icon.

Shows that Polisher is running and offers: run the menu, switch model, pause hotkeys,
open the configuration, toggle start-at-login and quit. Best effort: if no tray is
available (some Linux desktops), Polisher simply runs without it.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from importlib import resources

from . import autostart, paths


def open_path(path) -> None:
    """Open a file with the user's default application."""
    path = str(path)
    try:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except OSError:
        pass


def _ensure_config_file() -> None:
    target = paths.config_file()
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        example = resources.files("polisher").joinpath("config.example.toml")
        target.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")


class Tray:
    def __init__(self, app, ui):
        self.app, self.ui = app, ui
        self.icon = None

    def start(self) -> bool:
        # Desktops without a tray host (e.g. stock GNOME) make pystray log full tracebacks.
        logging.getLogger("pystray").setLevel(logging.CRITICAL)
        try:
            import pystray
            from PIL import Image
        except Exception as exc:  # no display, no backend, missing Pillow...
            print(f"Tray icon unavailable: {str(exc).splitlines()[0] if str(exc) else exc}")
            return False

        with resources.files("polisher").joinpath("assets/icon.png").open("rb") as fh:
            image = Image.open(fh)
            image.load()
        Item, Menu = pystray.MenuItem, pystray.Menu
        app = self.app
        hotkeys = app.cfg.hotkeys

        def label(text: str, key: str) -> str:
            combo = hotkeys.get(key, "")
            return f"{combo.title()}    {text}" if combo else f"(off)    {text}"

        def model_items():
            from .app import short_model

            for provider, model in app.cfg.model_choices():
                yield Item(
                    f"{short_model(model)}  ({provider})",
                    lambda _i, _m, p=provider, m=model: app.switch_model(p, m),
                    checked=lambda _i, p=provider, m=model: (app.cfg.provider, app.cfg.model) == (p, m),
                    radio=True,
                )

        def toggle_autostart(_icon, _item):
            try:
                autostart.remove() if autostart.is_installed() else autostart.install()
            except Exception as exc:
                app._show_error(f"Could not change start at login: {exc}")

        def open_config(_icon, _item):
            _ensure_config_file()
            open_path(paths.config_file())

        menu = Menu(
            Item(lambda _i: f"Polisher — {app.cfg.model}", None, enabled=False),
            Menu.SEPARATOR,
            # Informational: clicking the tray would take focus away from the selected text.
            Item(label("polish selection", "polish"), None, enabled=False),
            Item(label("open the menu", "menu"), None, enabled=False),
            Item("Model", Menu(model_items)),
            Menu.SEPARATOR,
            Item("Pause hotkeys", lambda: setattr(app, "paused", not app.paused),
                 checked=lambda _i: app.paused),
            Item("Start at login", toggle_autostart, checked=lambda _i: autostart.is_installed()),
            Item("Open configuration", open_config),
            Menu.SEPARATOR,
            Item("Quit Polisher", self._quit),
        )
        self.icon = pystray.Icon("polisher", image, "Polisher", menu)
        app.on_model_change = self.refresh
        try:
            if sys.platform == "darwin":
                # AppKit objects must be created on the main thread, where Tk runs its loop.
                self.ui.call(self.icon.run_detached)
            else:
                threading.Thread(target=self.icon.run, daemon=True).start()
        except Exception as exc:
            print(f"Tray icon unavailable: {exc}")
            return False
        return True

    def refresh(self) -> None:
        if self.icon is not None:
            try:
                self.icon.update_menu()
            except Exception:
                pass

    def _quit(self, *_args) -> None:
        self.stop()
        self.ui.quit()

    def stop(self) -> None:
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:
                pass
