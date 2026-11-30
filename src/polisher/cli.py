"""Command line entry point: `polisher` (run), `polisher test`, `polisher history`, ..."""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from importlib import resources
from pathlib import Path

from . import __version__, autostart, paths
from .config import ConfigError, load_config, read_toml, validate_preset


def _load():
    try:
        return load_config()
    except ConfigError as exc:
        sys.exit(f"Config error: {exc}")


def cmd_run(args) -> None:
    from . import instance

    if instance.is_running():
        print("Polisher is already running. Use `polisher quit` to stop it.")
        return
    cfg = _load()
    try:
        from .ui import UI
    except ImportError:
        sys.exit("Tkinter is missing. On Debian/Ubuntu: sudo apt install python3-tk")
    from .app import App

    ui = UI(theme=str(cfg.general.get("theme", "auto")))
    app = App(cfg, ui)

    def on_command(command: str) -> None:
        if command == "quit":
            ui.quit()
        elif command == "menu":
            app.trigger(menu=True)
        elif command == "quick":
            app.trigger()
        elif command.startswith("mode:"):
            key = command[5:]
            if key in cfg.modes:
                app.trigger(mode_key=key)

    server = instance.Server(on_command)
    server.start()
    tray = None
    if cfg.general.get("tray", True) and not args.no_tray:
        from .tray import Tray

        tray = Tray(app, ui)
        tray.start()

    h = cfg.hotkeys
    print(f"Polisher {__version__} is running with {cfg.provider} · {cfg.model}")
    print(f"  {h.get('polish') or '(off)':<14} {cfg.general['default_mode']} the selection, replaced right away")
    print(f"  {h.get('menu') or '(off)':<14} open the menu (all actions, model switcher)")
    print("To undo a replacement use the app's own undo (Ctrl+Z, or Cmd+Z on macOS).")
    print("Quit from the tray icon, with `polisher quit`, or Ctrl+C here.")
    try:
        app.run()
    finally:
        server.stop()
        if tray is not None:
            tray.stop()
    # Exit right away: background threads of the keyboard hook and tray libraries can delay
    # interpreter shutdown or print errors while it tears their X11/AppKit handles down.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


def cmd_trigger(args) -> None:
    from . import instance

    command = f"mode:{args.action}" if args.action not in instance.COMMANDS else args.action
    reply = instance.send(command)
    if reply is None:
        sys.exit("Polisher is not running. Start it with `polisher` first.")
    if reply != "ok":
        sys.exit(f"Polisher replied: {reply}")


def cmd_quit(args) -> None:
    from . import instance

    print("Polisher stopped." if instance.send("quit") else "Polisher is not running.")


def cmd_model(args) -> None:
    from . import state

    cfg = _load()
    if args.reset:
        state.forget_model()
        cfg = _load()
        print(f"Using the model from config.toml: {cfg.provider} · {cfg.model}")
    elif args.model:
        provider, model = (args.model.split(":", 1) if ":" in args.model and
                           args.model.split(":", 1)[0] in cfg.providers
                           else (cfg.provider, args.model))
        cfg.select_model(provider, model)
        print(f"Now using {provider} · {model}")
    else:
        print(f"Current: {cfg.provider} · {cfg.model}\n")
        for provider, model in cfg.model_choices():
            mark = "*" if (provider, model) == (cfg.provider, cfg.model) else " "
            print(f" {mark} {provider}:{model}")
        print("\nSwitch with `polisher model PROVIDER:MODEL` (or just MODEL for the current "
              "provider),\nor from the menu / tray icon. `polisher model --reset` returns to config.toml.")
        return
    from . import instance

    if instance.is_running():
        print("Restart Polisher (`polisher quit`, then `polisher`) or switch from its menu "
              "to apply this to the running app.")


def cmd_init(args) -> None:
    target = paths.config_file()
    if target.exists() and not args.force:
        print(f"Keeping existing configuration: {target}")
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        example = resources.files("polisher").joinpath("config.example.toml")
        target.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"Wrote {target}")
    if not args.no_autostart:
        try:
            entry = autostart.install()
            print(f"Enabled automatic startup: {entry}")
            print("Polisher will start in the background at your next login.")
        except RuntimeError as exc:
            print(f"Automatic startup not configured: {exc}")


def cmd_config_path(args) -> None:
    print(paths.config_file())


def cmd_modes(args) -> None:
    cfg = _load()
    for key, mode in cfg.modes.items():
        extra = f"  [{mode.hotkey}]" if mode.hotkey else ""
        picks = f"  {mode.choice_label}: {', '.join(mode.choices)}" if mode.choices else ""
        print(f"{key:<14} {mode.label}{extra}{picks}")


def cmd_test(args) -> None:
    from .engine import Engine, EngineError

    cfg = _load()
    text = args.text if args.text is not None else sys.stdin.read()
    if args.mode not in cfg.modes:
        sys.exit(f"Unknown mode '{args.mode}'. Try: polisher modes")
    settings = dict(cfg.general)
    if args.provider:
        settings["provider"] = args.provider
    try:
        options = Engine(cfg).run(
            text, cfg.modes[args.mode], settings, choice=args.choice,
            n=args.suggestions,
        )
    except EngineError as exc:
        sys.exit(f"Error: {exc}")
    for i, option in enumerate(options, 1):
        print(f"--- option {i} ---\n{option}")


def cmd_history(args) -> None:
    from .history import History

    history = History()
    if args.clear:
        history.clear()
        print("History cleared.")
        return
    if args.restore is not None:
        entry = history.get(args.restore)
        if entry is None:
            sys.exit(f"No history entry #{args.restore}")
        import pyperclip

        pyperclip.copy(entry.original)
        print(f"Copied the original text of #{entry.id} to the clipboard.")
        return
    for e in history.recent(args.limit):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(e.ts))
        print(f"#{e.id}  {when}  {e.mode}  ({e.app})")
        print(f"   - {e.original[:100]!r}\n   + {e.result[:100]!r}")


def cmd_presets(args) -> None:
    target_dir = paths.presets_dir()
    if args.action == "list":
        found = sorted(target_dir.glob("*.toml")) if target_dir.is_dir() else []
        print("\n".join(p.name for p in found) or "No presets installed.")
        return
    source = args.source
    if not source:
        sys.exit("Usage: polisher presets add FILE_OR_URL")
    if source.startswith(("http://", "https://")):
        import httpx

        try:
            response = httpx.get(source, timeout=15, follow_redirects=True)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            sys.exit(f"Download failed: {exc}")
        name, content = Path(source.split("?")[0]).name, response.text
    else:
        src = Path(source).expanduser()
        if not src.is_file():
            sys.exit(f"File not found: {src}")
        name, content = src.name, src.read_text(encoding="utf-8")
    if not name.endswith(".toml"):
        name += ".toml"
    target_dir.mkdir(parents=True, exist_ok=True)
    dest = target_dir / Path(name).name
    dest.write_text(content, encoding="utf-8")
    try:
        validate_preset(read_toml(dest))
        load_config()
    except ConfigError as exc:
        dest.unlink(missing_ok=True)
        sys.exit(f"Rejected preset: {exc}")
    print(f"Installed {dest.name}. Run `polisher modes` to see what it added.")


def cmd_doctor(args) -> None:

    from . import clipboard, instance
    from .providers import has_key, needs_key

    ok = lambda flag: "ok  " if flag else "FAIL"  # noqa: E731
    print(f"Polisher {__version__} on {sys.platform}, Python {sys.version.split()[0]}")
    try:
        import tkinter  # noqa: F401
        print(f"[{ok(True)}] tkinter")
    except ImportError:
        print(f"[{ok(False)}] tkinter missing (Debian/Ubuntu: sudo apt install python3-tk)")
    try:
        import pyperclip

        pyperclip.copy("polisher-check")
        print(f"[{ok(pyperclip.paste() == 'polisher-check')}] clipboard")
    except Exception as exc:
        print(f"[{ok(False)}] clipboard: {exc}")
    try:
        import pynput.keyboard  # noqa: F401
        print(f"[{ok(True)}] pynput (keyboard hooks)")
    except Exception as exc:
        print(f"[{ok(False)}] pynput: {str(exc).splitlines()[-1]}")
    if sys.platform.startswith("linux"):
        if clipboard.is_wayland():
            print("[WARN] Wayland session: apps cannot register global hotkeys. Bind these "
                  "commands to shortcuts in your desktop settings instead:")
            print("         polisher trigger quick    and    polisher trigger menu")
            tools = [t for t in ("wtype", "ydotool", "wl-paste") if shutil.which(t)]
            print(f"[{ok(bool(tools))}] Wayland helpers: {', '.join(tools) or 'none'} "
                  "(install wl-clipboard, plus wtype or ydotool for automatic paste)")
        else:
            print(f"[{ok(bool(shutil.which('xdotool')))}] xdotool (per-app profiles, refocusing)")
    if sys.platform == "darwin":
        print("[INFO] macOS: allow Polisher (or your terminal) under System Settings > Privacy & "
              "Security > Accessibility and Input Monitoring.")
    print(f"[INFO] {'running' if instance.is_running() else 'not running'}")
    try:
        cfg = load_config()
    except ConfigError as exc:
        print(f"[{ok(False)}] config: {exc}")
        return
    print(f"[{ok(True)}] config ({paths.config_file()} {'found' if paths.config_file().exists() else 'not found, using defaults'})")
    name, pcfg = cfg.provider, cfg.providers[cfg.provider]
    print(f"[INFO] provider '{name}', model '{cfg.model}'")
    if needs_key(name, pcfg):
        print(f"[{ok(has_key(pcfg))}] API key for '{name}' "
              f"({'api_key in config' if pcfg.get('api_key') else pcfg.get('api_key_env')})")
    else:
        print(f"[INFO] '{name}' at {pcfg.get('base_url')} (no key needed)")
    if args.ping:
        from .engine import Engine, EngineError

        try:
            started = time.monotonic()
            Engine(cfg).run("This sentence need fixing.", cfg.modes["polish"], dict(cfg.general),
                            choice="light", n=1)
            print(f"[{ok(True)}] model answered in {time.monotonic() - started:.1f}s")
        except EngineError as exc:
            print(f"[{ok(False)}] model request: {exc}")


def cmd_autostart(args) -> None:
    if args.action == "install":
        try:
            print(f"Enabled automatic startup: {autostart.install()}")
        except RuntimeError as exc:
            sys.exit(str(exc))
    elif args.action == "remove":
        print("Automatic startup removed." if autostart.remove() else "No autostart entry was installed.")
    else:
        print(f"Automatic startup: {'enabled' if autostart.is_installed() else 'disabled'}")
        if autostart.is_installed():
            print(autostart.location())


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="polisher", description="Polish text anywhere with an LLM.")
    parser.add_argument("--version", action="version", version=f"polisher {__version__}")
    sub = parser.add_subparsers(dest="cmd")
    p = sub.add_parser("run", help="start the background app (default)")
    p.add_argument("--no-tray", action="store_true", help="do not show the tray icon")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("trigger", help="act on the selection in the running app (bind to a desktop shortcut)")
    p.add_argument("action", nargs="?", default="menu", help="menu (default), quick, or a mode name such as translate")
    p.set_defaults(func=cmd_trigger)
    sub.add_parser("quit", help="stop the running app").set_defaults(func=cmd_quit)
    p = sub.add_parser("model", help="show or switch the model")
    p.add_argument("model", nargs="?", help="PROVIDER:MODEL or MODEL (for the current provider)")
    p.add_argument("--reset", action="store_true", help="go back to the model set in config.toml")
    p.set_defaults(func=cmd_model)
    p = sub.add_parser("init", help="write a commented config file")
    p.add_argument("--force", action="store_true")
    p.add_argument("--no-autostart", action="store_true", help="do not enable automatic startup")
    p.set_defaults(func=cmd_init)
    sub.add_parser("config-path", help="print the config file location").set_defaults(func=cmd_config_path)
    sub.add_parser("modes", help="list available modes").set_defaults(func=cmd_modes)
    p = sub.add_parser("doctor", help="check that everything needed is installed")
    p.add_argument("--ping", action="store_true", help="also send a tiny test request to the model")
    p.set_defaults(func=cmd_doctor)
    p = sub.add_parser("test", help="run a mode on some text without the GUI")
    p.add_argument("text", nargs="?", help="text to edit (reads stdin if omitted)")
    p.add_argument("--mode", default="polish")
    p.add_argument("--choice", help="tone or language for modes that have choices (e.g. --mode translate --choice italian)")
    p.add_argument("--provider")
    p.add_argument("--suggestions", type=int)
    p.set_defaults(func=cmd_test)
    p = sub.add_parser("history", help="show, restore or clear the local history")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--restore", type=int, metavar="ID", help="copy that entry's original text to the clipboard")
    p.add_argument("--clear", action="store_true")
    p.set_defaults(func=cmd_history)
    p = sub.add_parser("presets", help="install or list shared prompt presets")
    p.add_argument("action", choices=["add", "list"])
    p.add_argument("source", nargs="?", help="file path or URL of a preset .toml")
    p.set_defaults(func=cmd_presets)
    p = sub.add_parser("autostart", help="manage automatic desktop startup")
    p.add_argument("action", choices=["install", "remove", "status"], nargs="?", default="status")
    p.set_defaults(func=cmd_autostart)

    args = parser.parse_args(argv)
    if not args.cmd:
        args = parser.parse_args(["run", *(argv or [])])
    args.func(args)


def gui_main() -> None:
    """Entry point without a console window (polisherw / the Windows Start-up entry)."""
    main(["run"])
