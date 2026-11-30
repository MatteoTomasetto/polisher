"""Glue: hotkey -> capture selection -> LLM -> (menu / preview) -> paste."""
from __future__ import annotations

import threading
import time
import traceback

from . import clipboard, state
from .activewin import get_active_window, reactivate
from .config import Config
from .engine import Engine, EngineError
from .history import History
from .hotkeys import Hotkeys
from .menu import BACK, CUSTOM_PROMPT, REGENERATE, SWITCH_MODEL, Copy, Item
from .modes import Mode

_BUSY_LABELS = {
    "polish": "Polishing", "rephrase": "Rephrasing", "translate": "Translating",
    "compress": "Compressing", "expand": "Expanding", "synonym": "Finding synonyms",
    "custom_prompt": "Applying your instruction",
}


def short_model(model: str) -> str:
    """'anthropic/claude-sonnet-5-5' -> 'claude-sonnet-5-5' (for compact labels)."""
    return model.rsplit("/", 1)[-1] if model.count("/") == 1 else model


class App:
    def __init__(self, cfg: Config, ui, engine: Engine | None = None, history: History | None = None):
        self.cfg, self.ui = cfg, ui
        self.engine = engine or Engine(cfg)
        if history is None and cfg.general.get("history", True):
            history = History()
        self.history = history
        self._lock = threading.Lock()
        self._last_choice: dict[str, str] = {}  # remembered per mode while the app runs
        self._last_popup_pos = (40, 40)
        self.paused = False
        self.on_model_change = None  # callback, set by the tray icon

        bindings = {
            cfg.hotkeys.get("polish", ""): lambda: self.trigger(),
            cfg.hotkeys.get("menu", ""): lambda: self.trigger(menu=True),
        }
        for key, mode in cfg.modes.items():
            if mode.hotkey:
                bindings[mode.hotkey] = lambda k=key: self.trigger(mode_key=k)
        self.hotkeys = Hotkeys(bindings)

    def run(self) -> None:
        self.hotkeys.start()
        # Load the provider SDK and open its connection now, off the UI thread, so the
        # first hotkey press is as fast as later ones.
        prewarm = getattr(self.engine, "prewarm", None)
        if prewarm:
            prewarm(self.cfg.general)
        try:
            self.ui.mainloop()
        except KeyboardInterrupt:
            pass
        finally:
            self.hotkeys.stop()

    # -- entry points -------------------------------------------------------------------
    def trigger(self, *, mode_key: str | None = None, menu: bool = False) -> None:
        """menu=False is the quick path: one result, pasted straight away."""
        if self.paused:
            return
        if not self._lock.acquire(blocking=False):
            self._show_status("Polisher is already working", self._last_popup_pos)
            return
        try:
            self._process(mode_key, menu)
        except (EngineError, clipboard.ClipboardError) as exc:
            self._show_error(str(exc))
        except Exception as exc:  # never let a hotkey thread die silently
            traceback.print_exc()
            self._show_error(f"Unexpected error: {exc}")
        finally:
            self._lock.release()

    def trigger_async(self, **kwargs) -> None:
        """Run trigger() on a worker thread (for the tray icon and `polisher trigger`)."""
        threading.Thread(target=lambda: self.trigger(**kwargs), daemon=True).start()

    def switch_model(self, provider: str, model: str) -> None:
        self.cfg.select_model(provider, model)
        forget = getattr(self.engine, "forget", None)
        if forget:
            forget(provider)
        prewarm = getattr(self.engine, "prewarm", None)
        if prewarm:
            prewarm(self.cfg.general)
        if self.on_model_change:
            self.on_model_change()

    # -- feedback -----------------------------------------------------------------------
    def _show_error(self, message: str) -> None:
        """Show failures at the popup/menu location instead of the screen corner."""
        show = getattr(self.ui, "show_error", None)
        if show:
            show(message, self._last_popup_pos, 9000)
        else:  # compatibility with small test/fake UIs
            self.ui.toast(message, 9000)

    def _show_status(self, message: str, pos=None, kind: str = "info") -> None:
        show = getattr(self.ui, "show_status", None)
        if show:
            try:
                show(message, pos or self._last_popup_pos, 2600, kind=kind)
            except TypeError:  # older/fake UIs without the kind argument
                show(message, pos or self._last_popup_pos, 2600)
        else:
            self.ui.toast(message, 2600)

    # -- menu steps -----------------------------------------------------------------------
    def _pick_choice(self, mode, pos) -> str | None:
        last = self._last_choice.get(mode.key) or mode.default()
        start = mode.choices.index(last) if last in mode.choices else 0
        items = [Item(c, c[:1].upper() + c[1:], description=mode.describe(c)) for c in mode.choices]
        choice = self.ui.pick(mode.label.capitalize(), items, pos, start=start, allow_custom=True,
                              subtitle=mode.choice_label.capitalize(), back=True)
        if choice and choice is not BACK:
            self._last_choice[mode.key] = choice
        return choice

    def _pick_model(self, pos):
        """Model switcher. Returns True if a model was picked, BACK, or None (dismissed)."""
        discovered: dict[str, list[str]] = {}
        for name in self.cfg.usable_providers():
            if self.cfg.providers[name].get("kind", name) == "ollama":
                try:
                    discovered[name] = self.engine.provider(name).list_models()
                except Exception:
                    pass
        choices = self.cfg.model_choices(discovered)
        current = (self.cfg.provider, self.cfg.model)
        items = [Item(f"{p}\t{m}", m, description=p, checked=(p, m) == current) for p, m in choices]
        picked = self.ui.pick("Change model", items, pos, allow_custom=True,
                              subtitle="or type a model id", back=True)
        if picked is None or picked is BACK:
            return picked
        provider, _, model = picked.partition("\t")
        if not model:  # free text: a model id for the current provider
            provider, model = self.cfg.provider, picked.strip()
        self.switch_model(provider, model)
        self._show_status(f"Now using {model}", pos, kind="ok")
        return True

    def _menu_items(self) -> list[Item]:
        from .ui_icons import mode_icon

        items = [Item(k, m.label.capitalize(), submenu=bool(m.choices), description=m.description,
                      icon=mode_icon(k)) for k, m in self.cfg.modes.items()]
        items.append(Item(CUSTOM_PROMPT, "Custom instruction", separator=True,
                          description="Tell the model what to do", icon="pencil"))
        items.append(Item(SWITCH_MODEL, "Change model", submenu=True,
                          description="Choose the model", icon="chip"))
        return items

    def _ask_custom_prompt(self, pos):
        """The instruction text, BACK, or None."""
        recent = [p for p in state.load().get("recent_prompts", []) if isinstance(p, str)]
        try:
            prompt = self.ui.ask_prompt(pos, recent=recent, back=True)
        except TypeError:  # older/fake UIs
            prompt = self.ui.ask_prompt(pos)
        if prompt is BACK:
            return BACK
        if prompt and prompt.strip():
            data = state.load()
            data["recent_prompts"] = [prompt.strip()] + [p for p in recent if p != prompt.strip()][:7]
            state.save(data)
            return prompt.strip()
        return None

    def _menu_flow(self, pos, window):
        """Main menu and its submenus, where every step can go back.

        Returns (mode, choice, settings), or None if the user dismissed the menu.
        """
        while True:
            settings = self.cfg.settings_for(window)
            picked = self.ui.pick("Polisher", self._menu_items(), pos)
            if picked is None or picked is BACK:
                return None
            if picked == SWITCH_MODEL:
                if self._pick_model(pos) is None:
                    return None
                continue  # back to the main menu, with the new model
            if picked == CUSTOM_PROMPT:
                prompt = self._ask_custom_prompt(pos)
                if prompt is BACK:
                    continue
                if prompt is None:
                    return None
                # A one-off instruction is a complete editing action, not a tone/choice.
                # Keep it as a first-class Mode so it follows the exact same engine,
                # preview, error-reporting and paste path as built-in actions.
                return Mode(key="custom_prompt", label="custom instruction", prompt=prompt,
                            suggestions=1), None, settings
            mode = self.cfg.modes[picked]
            if not mode.choices:
                return mode, None, settings
            choice = self._pick_choice(mode, pos)
            if choice is BACK:
                continue
            if choice is None:
                return None
            return mode, choice, settings

    def _model_for(self, settings: dict) -> str:
        """The model that will actually run (a per-app profile may pick another provider)."""
        pcfg = self.cfg.providers.get(settings.get("provider", self.cfg.provider), {})
        return short_model(str(pcfg.get("model", self.cfg.model)))

    # -- main flow ----------------------------------------------------------------------
    def _process(self, mode_key: str | None, menu: bool) -> None:
        window = get_active_window()
        settings = self.cfg.settings_for(window)
        prewarm = getattr(self.engine, "prewarm", None)
        if prewarm:  # opens the TLS connection while we copy and while the user picks
            prewarm(settings)
        self.hotkeys.wait_for_release()
        previous = clipboard.read()
        restore_clipboard = True
        focus_moved = False  # did one of our windows take keyboard focus from the app?
        try:
            text = clipboard.copy_selection()
            if not text.strip():
                self._show_status("Select some text first", self._last_popup_pos)
                return

            pos = self.ui.pointer()
            self._last_popup_pos = pos
            if menu:
                focus_moved = True
                picked_menu = self._menu_flow(pos, window)
                if picked_menu is None:
                    return
                mode, choice, settings = picked_menu
                count, preview = None, settings.get("preview", True)
            else:
                mode = self.cfg.modes[mode_key or settings["default_mode"]]
                choice = mode.default() if mode.choices else None
                count = settings.get("quick_suggestions", 1)
                preview = settings.get("quick_preview", False)

            while True:
                label = mode.label.capitalize() + (f" · {choice[:1].upper()}{choice[1:]}" if choice else "")
                options = self._run_engine(text, mode, settings, choice, count, pos)
                if not preview:
                    chosen = options[0]
                    break
                focus_moved = True
                try:
                    chosen = self.ui.review(text, options, label, back=menu)
                except TypeError:  # older/fake UIs without the back argument
                    chosen = self.ui.review(text, options, label)
                if chosen is BACK:  # back to the menu to pick another action
                    picked_menu = self._menu_flow(pos, window)
                    if picked_menu is None:
                        self._show_status("Cancelled — original text kept", pos)
                        return
                    mode, choice, settings = picked_menu
                    continue
                if chosen is not REGENERATE:
                    break

            if chosen is None:
                self._show_status("Cancelled — original text kept", pos)
                return
            if isinstance(chosen, Copy):
                clipboard.write(chosen.text)
                restore_clipboard = False
                self._show_status("Copied to the clipboard", pos, kind="ok")
                return
            if chosen.strip() == text.strip():
                self._show_status("No changes suggested — original text kept", pos)
                return

            if focus_moved:
                # Our window took keyboard focus: give it back to the original application
                # before sending the paste keystroke.
                reactivate(window)
                time.sleep(0.15)
            try:
                clipboard.paste_text(chosen)  # one paste = one undo step in the app
            except clipboard.PasteUnavailable:
                restore_clipboard = False  # leave the result for the user to paste
                self._show_status("Result copied — press Ctrl+V to paste it", pos, kind="ok")
                return
            if self.history is not None:
                self.history.add(
                    app=window.app or window.title,
                    mode=f"{mode.key}:{choice}" if choice else mode.key,
                    provider=f"{settings.get('provider', '')}:{self._model_for(settings)}",
                    original=text, result=chosen,
                )
            self._show_status("Text replaced", pos, kind="ok")
        finally:
            if restore_clipboard:
                clipboard.write(previous)

    def _run_engine(self, text, mode, settings, choice, count, pos) -> list[str]:
        busy = _BUSY_LABELS.get(mode.key, f"Working on {mode.label}")
        self.ui.show_busy(f"{busy}...", pos)
        try:
            options = self.engine.run(
                text, mode, settings,
                n=(1 if mode.key == "custom_prompt" else count),
                choice=choice,
            )
        finally:
            self.ui.hide_busy()
        if not options or not any(option.strip() for option in options):
            raise EngineError("The model returned an empty result.")
        return options
