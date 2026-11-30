"""Review actions (regenerate, copy), the model switcher, paste fallback and focus handling."""
import pytest

import polisher.app as app_module
from polisher.activewin import WindowInfo, parse_xdotool
from polisher.app import App
from polisher.config import load_config
from polisher.menu import BACK, CUSTOM_PROMPT, REGENERATE, SWITCH_MODEL, Copy
from polisher.theme import DARK, LIGHT, palette


class FakeUI:
    def __init__(self, picks=(), reviews=()):
        self.picks, self.reviews = list(picks), list(reviews)
        self.messages, self.review_calls, self.menus = [], 0, []

    def pointer(self):
        return (10, 10)

    def pick(self, title, items, pos, **kwargs):
        self.menus.append((title, [i.value for i in items], kwargs))
        return self.picks.pop(0)

    def show_busy(self, *a):
        pass

    def hide_busy(self):
        pass

    def review(self, original, options, title, **kwargs):
        self.review_calls += 1
        return self.reviews.pop(0)

    def show_status(self, message, pos, ms, kind="info"):
        self.messages.append(message)

    def show_error(self, message, pos, ms):
        self.messages.append("ERROR: " + message)


class CountingEngine:
    def __init__(self):
        self.calls = 0
        self.forgotten = []

    def run(self, *a, **k):
        self.calls += 1
        return [f"result {self.calls}"]

    def forget(self, name=None):
        self.forgotten.append(name)

    def prewarm(self, settings):
        pass


@pytest.fixture
def env(monkeypatch):
    writes, reactivated = [], []
    monkeypatch.setattr(app_module, "get_active_window", lambda: WindowInfo(window_id="42"))
    monkeypatch.setattr(app_module, "reactivate", lambda w: reactivated.append(w.window_id))
    monkeypatch.setattr(app_module.clipboard, "read", lambda: "previous")
    monkeypatch.setattr(app_module.clipboard, "copy_selection", lambda: "some text")
    monkeypatch.setattr(app_module.clipboard, "write", lambda v: writes.append(v))
    monkeypatch.setattr(app_module.clipboard, "paste_text", lambda v: writes.append("PASTE:" + v))
    monkeypatch.setattr(app_module.time, "sleep", lambda *_: None)
    return writes, reactivated


def make(ui, engine=None):
    return App(load_config(), ui, engine=engine or CountingEngine(), history=None)


def test_regenerate_asks_the_model_again(env):
    writes, _ = env
    engine = CountingEngine()
    ui = FakeUI(picks=["compress"], reviews=[REGENERATE, "result 2"])
    make(ui, engine)._process(None, True)
    assert engine.calls == 2 and ui.review_calls == 2
    assert "PASTE:result 2" in writes


def test_copy_leaves_result_on_clipboard_without_pasting(env):
    writes, _ = env
    ui = FakeUI(picks=["compress"], reviews=[Copy("edited result")])
    make(ui)._process(None, True)
    assert writes[-1] == "edited result"  # previous clipboard NOT restored
    assert not any(w.startswith("PASTE:") for w in writes)


def test_quick_path_does_not_refocus(env):
    writes, reactivated = env
    make(FakeUI())._process("compress", False)
    assert "PASTE:result 1" in writes and reactivated == []
    assert writes[-1] == "previous"


def test_menu_path_refocuses_before_paste(env):
    _, reactivated = env
    make(FakeUI(picks=["compress"], reviews=["done"]))._process(None, True)
    assert reactivated == ["42"]


def test_model_switch_from_menu_then_action(env):
    engine = CountingEngine()
    ui = FakeUI(picks=[SWITCH_MODEL, "anthropic\tclaude-sonnet-5-5", "compress"], reviews=["ok"])
    app = make(ui, engine)
    app._process(None, True)
    assert (app.cfg.provider, app.cfg.model) == ("anthropic", "claude-sonnet-5-5")
    assert "anthropic" in engine.forgotten
    assert ui.menus[0][0] == "Polisher" and ui.menus[1][0] == "Change model" and ui.menus[2][0] == "Polisher"


def test_paste_unavailable_keeps_result_on_clipboard(env, monkeypatch):
    writes, _ = env

    def no_paste(text):
        writes.append(text)
        raise app_module.clipboard.PasteUnavailable("no")

    monkeypatch.setattr(app_module.clipboard, "paste_text", no_paste)
    ui = FakeUI()
    make(ui)._process("compress", False)
    assert writes[-1] == "result 1"
    assert any("Ctrl+V" in m for m in ui.messages)


def test_paused_ignores_hotkeys(env):
    writes, _ = env
    app = make(FakeUI())
    app.paused = True
    app.trigger()
    assert writes == []


def test_parse_xdotool_single_call_output():
    out = "WINDOW=4194316\nX=1\nY=2\nWIDTH=3\nHEIGHT=4\nSCREEN=0\n99999999\nPaper.tex - Overleaf"
    info = parse_xdotool(out)
    assert info.window_id == "4194316" and info.title == "Paper.tex - Overleaf"


def test_palette_setting():
    assert palette("light") is LIGHT and palette("dark") is DARK


def test_back_from_a_submenu_returns_to_the_main_menu(env):
    writes, _ = env
    ui = FakeUI(picks=["polish", BACK, "compress"], reviews=["done"])
    make(ui)._process(None, True)
    assert [m[0] for m in ui.menus] == ["Polisher", "Polish", "Polisher"]
    assert ui.menus[1][2]["back"] is True
    assert "PASTE:done" in writes


def test_back_from_custom_instruction(env):
    class PromptUI(FakeUI):
        def ask_prompt(self, pos, **kw):
            return BACK

    ui = PromptUI(picks=[CUSTOM_PROMPT, "compress"], reviews=["ok"])
    make(ui)._process(None, True)
    assert [m[0] for m in ui.menus] == ["Polisher", "Polisher"]


def test_back_from_review_picks_another_action(env):
    writes, _ = env
    engine = CountingEngine()
    ui = FakeUI(picks=["compress", "expand"], reviews=[BACK, "expanded"])
    make(ui, engine)._process(None, True)
    assert engine.calls == 2 and "PASTE:expanded" in writes


def test_menu_rows_have_descriptions_and_no_model_names(env):
    app = make(FakeUI())
    items = app._menu_items()
    assert all(i.description for i in items)
    assert not any(app.cfg.model in (i.label + i.hint + i.description) for i in items)
