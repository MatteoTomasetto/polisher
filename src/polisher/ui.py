"""Tk interface: the popup menu, busy indicator, status/error popups, the custom-prompt
editor and the review window.

Tk must live on the main thread, so the hotkey worker talks to it through a queue:
ask() runs a builder on the Tk thread and blocks until the window reports a result.
"""
from __future__ import annotations

import queue
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable
from concurrent.futures import Future

from . import fonts
from .diffview import similarity, word_diff
from .menu import REGENERATE, Copy, Item
from .theme import Palette, palette

__all__ = ["UI", "Item"]

# The bundled Inter font first (see fonts.py), then the platform UI font.
_FONT_CANDIDATES = {
    "win32": (fonts.FAMILY, "Segoe UI Variable Text", "Segoe UI", "Arial"),
    "darwin": (fonts.FAMILY, "SF Pro Text", ".AppleSystemUIFont", "Helvetica Neue"),
    "linux": (fonts.FAMILY, "Cantarell", "Ubuntu", "Noto Sans", "Liberation Sans", "DejaVu Sans"),
}
_MENU_WIDTH = 300
_MOD = "⌘" if sys.platform == "darwin" else "Ctrl+"  # shortcut modifier shown in hints


def _enable_windows_dpi_awareness() -> None:
    """Without this, Windows bitmap-scales Tk windows on HiDPI screens and text looks blurry."""
    if sys.platform != "win32":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _words(text: str) -> int:
    return len(text.split())


class UI:
    def __init__(self, theme: str = "auto") -> None:
        _enable_windows_dpi_awareness()
        fonts.register()  # must happen before Tk starts and loads its font list
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Polisher")
        self.p: Palette = palette(theme)
        available = set(tkfont.families(self.root))
        platform = "win32" if sys.platform == "win32" else ("darwin" if sys.platform == "darwin" else "linux")
        family = next((f for f in _FONT_CANDIDATES[platform] if f in available),
                      tkfont.nametofont("TkDefaultFont").actual("family"))
        base = 13 if sys.platform == "darwin" else 11  # macOS points render smaller
        self.font = tkfont.Font(root=self.root, family=family, size=base)
        self.small = tkfont.Font(root=self.root, family=family, size=base - 2)
        if family == fonts.FAMILY and fonts.HEADING_FAMILY in available:
            self.heading = tkfont.Font(root=self.root, family=fonts.HEADING_FAMILY, size=base)
        else:
            self.heading = tkfont.Font(root=self.root, family=family, size=base, weight="bold")
        self.body_font = tkfont.Font(root=self.root, family=family, size=base + 3)
        self._jobs: queue.Queue = queue.Queue()
        self._busy: tk.Toplevel | None = None
        self._popups: list[tk.Toplevel] = []
        self.root.after(20, self._pump)

    # -- thread plumbing ------------------------------------------------------
    def mainloop(self) -> None:
        self.root.mainloop()

    def _pump(self) -> None:
        try:
            while True:
                builder, future = self._jobs.get_nowait()

                def done(value, future=future):
                    if future is not None and not future.done():
                        future.set_result(value)

                try:
                    builder(self.root, done)
                except Exception as exc:  # hand the error to the waiting worker
                    if future is not None and not future.done():
                        future.set_exception(exc)
        except queue.Empty:
            pass
        self.root.after(20, self._pump)

    def ask(self, builder: Callable):
        future: Future = Future()
        self._jobs.put((builder, future))
        return future.result()

    def post(self, builder: Callable) -> None:
        self._jobs.put((builder, None))

    def call(self, fn: Callable[[], None]) -> None:
        """Run fn on the Tk thread (used by the tray icon and the IPC server)."""
        self.post(lambda root, done: fn())

    def pointer(self) -> tuple[int, int]:
        return self.ask(lambda root, done: done(root.winfo_pointerxy()))

    def quit(self) -> None:
        self.post(lambda root, done: root.quit())

    # -- helpers ----------------------------------------------------------------
    def _borderless(self, root, interactive: bool = False) -> tk.Toplevel:
        """Undecorated window. Passive ones (busy hint, toast) never take focus from your app;
        interactive ones (the menu) must be able to receive keystrokes."""
        win = tk.Toplevel(root)
        if interactive and sys.platform == "darwin":
            try:  # a borderless window that can still become the key window
                win.tk.call("::tk::unsupported::MacWindowStyle", "style", win._w, "plain", "none")
            except tk.TclError:
                win.overrideredirect(True)
        else:
            win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=self.p.border)
        if sys.platform == "win32":
            win.after_idle(lambda: self._round_corners(win))
        return win

    @staticmethod
    def _round_corners(win: tk.Toplevel) -> None:
        """Windows 11: native rounded corners and shadow for our borderless popups."""
        try:
            import ctypes

            hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
            preference = ctypes.c_int(2)  # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, 33, ctypes.byref(preference), ctypes.sizeof(preference))  # CORNER_PREFERENCE
        except Exception:
            pass  # Windows 10 and older: square corners

    @staticmethod
    def _place(win: tk.Toplevel, x: int, y: int) -> None:
        win.update_idletasks()
        width, height = win.winfo_reqwidth(), win.winfo_reqheight()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        if y + height > sh:  # not enough room below the pointer: open above it
            y = max(0, y - height - 24)
        x = max(0, min(x, sw - width))
        win.geometry(f"+{x}+{y}")

    def _label(self, parent, text, *, fg=None, font=None, bg=None, **kw) -> tk.Label:
        return tk.Label(parent, text=text, bg=bg or self.p.bg, fg=fg or self.p.fg,
                        font=font or self.font, **kw)

    def _button(self, parent, text, command, *, primary=False) -> tk.Label:
        """Flat button built from a Label: native tk.Button ignores colours on macOS."""
        p = self.p
        bg, fg, hover = (p.accent, p.accent_fg, p.accent_hover) if primary else (p.row, p.fg, p.border)
        btn = tk.Label(parent, text=text, bg=bg, fg=fg, font=self.font, padx=16, pady=7,
                       cursor="hand2")
        btn.bind("<Button-1>", lambda _e: command())
        btn.bind("<Enter>", lambda _e: btn.configure(bg=hover))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
        return btn

    @staticmethod
    def _win_foreground(win: tk.Toplevel) -> None:
        """Windows only: a background process may not take the foreground unless it briefly
        attaches to the input queue of the current foreground window."""
        import ctypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        foreground = user32.GetForegroundWindow()
        this_thread = kernel32.GetCurrentThreadId()
        other = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
        attach = bool(other) and other != this_thread
        if attach:
            user32.AttachThreadInput(this_thread, other, True)
        try:
            user32.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
        finally:
            if attach:
                user32.AttachThreadInput(this_thread, other, False)

    @staticmethod
    def _grab_focus(win: tk.Toplevel, grab: bool = True) -> None:
        """Get keyboard focus for a window, trying a few times after it appears.

        Linux: Tk never gives X11 focus to borderless windows (and its own focus_get() can
        claim we have it), so a global grab routes the keyboard to the popup until it closes.
        Windows / macOS: best effort, see README; the mouse always works.
        """
        def attempt() -> None:
            try:
                if not win.winfo_exists():
                    return
                win.lift()
                win.focus_force()
                if sys.platform == "win32":
                    UI._win_foreground(win)
                elif grab and sys.platform.startswith("linux"):
                    win.grab_set_global()
            except Exception:
                pass

        if sys.platform == "darwin":
            import os
            import subprocess

            try:
                subprocess.Popen(
                    ["osascript", "-e", 'tell application "System Events" to set frontmost of '
                     f"(first process whose unix id is {os.getpid()}) to true"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            except OSError:
                pass
        for delay in (10, 60, 130, 250, 450):
            win.after(delay, attempt)

    # -- popup menu ------------------------------------------------------------------
    def pick(self, title: str, items: list[Item], pos: tuple[int, int], *, start: int = 0,
             allow_custom: bool = False, subtitle: str = "") -> str | None:
        """Show a small menu near pos. Keys: arrows, enter, esc, 1-9, or type to filter.

        With allow_custom, whatever you type can be chosen as a free-text value.
        subtitle is shown as a small chip in the header (e.g. the active model).
        Returns the chosen value, or None if dismissed.
        """
        p = self.p

        def build(root, done):
            win = self._borderless(root, interactive=True)
            inner = tk.Frame(win, bg=p.bg)
            inner.pack(padx=1, pady=1, fill="both", expand=True)
            top = tk.Frame(inner, bg=p.bg)
            top.pack(fill="x", padx=14, pady=(11, 8))
            header = self._label(top, title, font=self.heading, anchor="w")
            header.pack(side="left")
            if subtitle:
                self._label(top, subtitle, fg=p.muted, font=self.small, bg=p.row,
                            padx=7, pady=1).pack(side="right")
            tk.Frame(inner, bg=p.border, height=1).pack(fill="x")
            body = tk.Frame(inner, bg=p.bg)
            body.pack(fill="x", padx=6, pady=6)
            tk.Frame(inner, bg=p.border, height=1).pack(fill="x")
            footer = self._label(inner, "Enter select    Esc close    type to search",
                                 fg=p.muted, font=self.small, anchor="w", padx=14, pady=6)
            footer.pack(fill="x")
            tk.Frame(inner, width=_MENU_WIDTH, height=0, bg=p.bg).pack()  # minimum width
            state = {"query": "", "index": start, "closed": False, "visible": [], "rows": []}

            def close(value):
                if state["closed"]:
                    return
                state["closed"] = True
                try:
                    win.grab_release()
                    win.destroy()
                except tk.TclError:
                    pass
                done(value)

            def visible() -> list[Item]:
                q = state["query"].strip().lower()
                if not q:
                    return list(items)
                found = [it for it in items if q in it.label.lower()]
                found.sort(key=lambda it: not it.label.lower().startswith(q))
                if allow_custom and not any(it.label.lower() == q for it in found):
                    found.append(Item(state["query"].strip(), f'use "{state["query"].strip()}"'))
                return found

            def choose(i):
                if 0 <= i < len(state["visible"]):
                    close(state["visible"][i].value)

            def paint():
                for i, (row, bar, label, hint) in enumerate(state["rows"]):
                    selected = i == state["index"]
                    shade = p.row if selected else p.bg
                    for widget in (row, label, hint):
                        widget.configure(bg=shade)
                    bar.configure(bg=p.accent if selected else shade)

            def hover(i):
                state["index"] = i
                paint()

            def render():
                for child in body.winfo_children():
                    child.destroy()
                state["rows"] = []
                state["visible"] = visible()
                state["index"] = max(0, min(state["index"], len(state["visible"]) - 1))
                header.configure(text=f"{title}  ›  {state['query']}" if state["query"] else title)
                if not state["visible"]:
                    self._label(body, "no match", fg=p.muted, anchor="w", padx=14,
                                pady=6).pack(fill="x")
                for i, item in enumerate(state["visible"]):
                    if item.separator and i and not state["query"]:
                        tk.Frame(body, bg=p.border, height=1).pack(fill="x", padx=8, pady=4)
                    row = tk.Frame(body, bg=p.bg, cursor="hand2")
                    bar = tk.Frame(row, width=3, bg=p.bg)
                    bar.pack(side="left", fill="y")
                    label = self._label(row, item.label, anchor="w", padx=11, pady=7)
                    label.pack(side="left", fill="x", expand=True)
                    if item.hint:
                        hint_text = item.hint + ("  ›" if item.submenu else "")
                    elif item.submenu:
                        hint_text = "›"
                    else:
                        hint_text = str(i + 1) if i < 9 else ""
                    hint = self._label(row, hint_text, fg=p.muted, font=self.small, padx=10)
                    hint.pack(side="right")
                    row.pack(fill="x")
                    for widget in (row, bar, label, hint):
                        widget.bind("<Button-1>", lambda e, i=i: choose(i))
                        widget.bind("<Enter>", lambda e, i=i: hover(i))
                    state["rows"].append((row, bar, label, hint))
                paint()
                self._place(win, pos[0], pos[1] + 14)

            def on_key(event):
                key = event.keysym
                if key == "Escape":
                    close(None)
                elif key in ("Return", "KP_Enter", "Right") and not (key == "Right" and state["query"]):
                    choose(state["index"])
                elif key == "Down" and state["visible"]:
                    hover((state["index"] + 1) % len(state["visible"]))
                elif key == "Up" and state["visible"]:
                    hover((state["index"] - 1) % len(state["visible"]))
                elif key == "BackSpace":
                    state["query"] = state["query"][:-1]
                    render()
                elif event.char and event.char.isdigit() and event.char != "0" and not state["query"]:
                    choose(int(event.char) - 1)
                elif event.char and event.char.isprintable() and (event.char != " " or state["query"]):
                    state["query"] += event.char
                    state["index"] = 0
                    render()

            def on_click(event):  # with the grab, clicks outside the popup arrive here
                inside = (0 <= event.x_root - win.winfo_rootx() < win.winfo_width()
                          and 0 <= event.y_root - win.winfo_rooty() < win.winfo_height())
                if not inside:
                    close(None)

            win.bind("<Key>", on_key)
            win.bind("<Button-1>", on_click, add="+")
            win.after(400, lambda: win.bind(
                "<FocusOut>", lambda e: close(None) if e.widget is win else None))
            win.after(60000, lambda: close(None))  # never leave a stuck popup behind
            render()
            self._grab_focus(win)

        return self.ask(build)

    def ask_prompt(self, pos: tuple[int, int], initial: str = "",
                   recent: list[str] | None = None) -> str | None:
        """A keyboard-focused editor for a one-off custom instruction."""
        p = self.p

        def build(root, done):
            # Do not make this window transient to the withdrawn root: on some Linux
            # window managers that hides the dialog while the hotkey worker waits.
            win = self._borderless(root, interactive=True)
            win.title("Polisher · custom instruction")
            width, height = 600, 360 + (40 if recent else 0)
            x = max(0, (win.winfo_screenwidth() - width) // 2)
            y = max(0, (win.winfo_screenheight() - height) // 3)
            win.geometry(f"{width}x{height}+{x}+{y}")
            state = {"closed": False}

            panel = tk.Frame(win, bg=p.bg)
            panel.pack(fill="both", expand=True, padx=1, pady=1)
            self._label(panel, "Custom instruction", font=self.heading, anchor="w").pack(
                fill="x", padx=20, pady=(16, 2))
            self._label(panel, "Describe what to do with the selected text, "
                        "for example: make it a polite reply.", fg=p.muted, anchor="w",
                        justify="left").pack(fill="x", padx=20, pady=(0, 12))

            shell = tk.Frame(panel, bg=p.border, padx=1, pady=1)
            shell.pack(fill="both", expand=True, padx=20, pady=(0, 10))
            editor = tk.Text(shell, wrap="word", bg=p.panel, fg=p.fg, insertbackground=p.accent,
                             selectbackground=p.select_bg, selectforeground=p.fg,
                             relief="flat", borderwidth=0, highlightthickness=0,
                             font=self.body_font, padx=12, pady=10, undo=True, height=5)
            editor.pack(fill="both", expand=True)
            if initial:
                editor.insert("1.0", initial)
                editor.tag_add("sel", "1.0", "end-1c")  # typing replaces it

            def use(text):
                editor.delete("1.0", "end")
                editor.insert("1.0", text)
                editor.focus_set()

            if recent:
                chips = tk.Frame(panel, bg=p.bg)
                chips.pack(fill="x", padx=20, pady=(0, 8))
                self._label(chips, "recent:", fg=p.muted, font=self.small).pack(side="left")
                for text in recent[:4]:
                    short = text if len(text) <= 28 else text[:26] + "…"
                    chip = self._label(chips, short, fg=p.fg, font=self.small, bg=p.row,
                                       padx=8, pady=2, cursor="hand2")
                    chip.pack(side="left", padx=(6, 0))
                    chip.bind("<Button-1>", lambda _e, t=text: use(t))

            foot = tk.Frame(panel, bg=p.bg)
            foot.pack(fill="x", padx=20, pady=(0, 16))

            def close(value):
                if state["closed"]:
                    return
                state["closed"] = True
                try:
                    win.grab_release()
                    win.destroy()
                except tk.TclError:
                    pass
                done(value)

            def submit(_event=None):
                value = editor.get("1.0", "end-1c").strip()
                if value:
                    close(value)
                else:
                    editor.focus_set()
                return "break"

            self._label(foot, f"{_MOD}Enter to apply", fg=p.muted, font=self.small).pack(side="left")
            self._button(foot, "Apply", submit, primary=True).pack(side="right")
            self._button(foot, "Cancel", lambda: close(None)).pack(side="right", padx=8)
            win.bind("<Control-Return>", submit)
            win.bind("<Command-Return>" if sys.platform == "darwin" else "<Control-KP_Enter>", submit)
            win.bind("<Escape>", lambda _e: close(None))
            win.protocol("WM_DELETE_WINDOW", lambda: close(None))
            self._grab_focus(win)
            editor.focus_set()

        return self.ask(build)

    # -- busy indicator, status and errors ------------------------------------------------
    def show_busy(self, message: str, pos: tuple[int, int]) -> None:
        p = self.p

        def build(root, done):
            self._hide_busy()
            win = self._borderless(root)
            frame = tk.Frame(win, bg=p.bg)
            frame.pack(padx=1, pady=1)
            size = 16
            canvas = tk.Canvas(frame, width=size, height=size, bg=p.bg, highlightthickness=0)
            canvas.pack(side="left", padx=(11, 0), pady=8)
            arc = canvas.create_arc(2, 2, size - 2, size - 2, start=0, extent=100,
                                    style="arc", outline=p.accent, width=2)
            label = self._label(frame, message, fg=p.fg, font=self.small, padx=9, pady=7)
            label.pack(side="left")
            secs = self._label(frame, "", fg=p.muted, font=self.small, padx=(0), pady=7)
            secs.pack(side="left", padx=(0, 12))
            self._place(win, pos[0] + 16, pos[1] + 20)
            self._busy = win
            started = time.monotonic()

            def spin(angle=0):
                if self._busy is not win or not win.winfo_exists():
                    return
                canvas.itemconfigure(arc, start=angle)
                elapsed = time.monotonic() - started
                secs.configure(text=f"{elapsed:.0f}s" if elapsed >= 2 else "")
                win.after(40, spin, (angle - 18) % 360)

            spin()

        self.post(build)

    def hide_busy(self) -> None:
        self.post(lambda root, done: self._hide_busy())

    def _hide_busy(self) -> None:
        if self._busy is not None:
            try:
                self._busy.destroy()
            except tk.TclError:
                pass
            self._busy = None

    def _popup(self, root, message: str, pos, ms: int, *, kind: str) -> None:
        p = self.p
        for old in self._popups:  # one message at a time
            try:
                old.destroy()
            except tk.TclError:
                pass
        win = self._borderless(root)
        self._popups = [win]
        panel = tk.Frame(win, bg=p.bg)
        panel.pack(padx=1, pady=1)
        color = {"ok": p.ok, "error": p.error}.get(kind, p.accent)
        row = tk.Frame(panel, bg=p.bg)
        row.pack(fill="x", padx=12, pady=(10, 10 if kind != "error" else 4))
        # drawn rather than typed: check/cross glyphs are missing from many fonts
        size = max(16, self.font.metrics("linespace"))
        icon = tk.Canvas(row, width=size, height=size, bg=p.bg, highlightthickness=0)
        icon.pack(side="left", anchor="n")
        m, w = size * 0.2, max(2, size // 9)
        if kind == "ok":
            icon.create_line(m, size * 0.52, size * 0.42, size - m * 1.2, size - m, m * 1.2,
                             fill=color, width=w, capstyle="round", joinstyle="round")
        elif kind == "error":
            icon.create_line(m, m, size - m, size - m, fill=color, width=w, capstyle="round")
            icon.create_line(m, size - m, size - m, m, fill=color, width=w, capstyle="round")
        else:
            r = size * 0.18
            icon.create_oval(size / 2 - r, size / 2 - r, size / 2 + r, size / 2 + r,
                             fill=color, outline=color)
        self._label(row, message, wraplength=420, justify="left", anchor="w",
                    padx=8).pack(side="left", fill="x")
        if kind == "error":
            self._label(panel, "click or esc to dismiss", fg=p.muted, font=self.small,
                        anchor="e", padx=12).pack(fill="x", pady=(0, 8))

        def close(_event=None):
            if win.winfo_exists():
                win.destroy()

        win.bind("<Button-1>", close)
        win.bind("<Escape>", close)
        if pos is None:
            self._place(win, win.winfo_screenwidth(), win.winfo_screenheight() - 90)
        else:
            self._place(win, pos[0] + 16, pos[1] + 20)
        win.after(ms, close)

    def toast(self, message: str, ms: int = 2600) -> None:
        self.post(lambda root, done: self._popup(root, message, None, ms, kind="info"))

    def show_status(self, message: str, pos: tuple[int, int], ms: int = 2600,
                    kind: str = "info") -> None:
        """A short message where the menu appeared (kind: info | ok)."""
        self.post(lambda root, done: self._popup(root, message, pos, ms, kind=kind))

    def show_error(self, message: str, pos: tuple[int, int], ms: int = 9000) -> None:
        self.post(lambda root, done: self._popup(root, message, pos, ms, kind="error"))

    # -- review window ------------------------------------------------------------------
    def review(self, original: str, options: list[str], title: str, *, model: str = ""):
        """Let the user compare suggestions with the original.

        Returns the text to paste (possibly edited), Copy(text), REGENERATE, or None.
        """
        p = self.p

        def build(root, done):
            win = tk.Toplevel(root)
            win.title(f"Polisher · {title}")
            win.configure(bg=p.bg)
            win.attributes("-topmost", True)
            win.minsize(520, 300)

            state = {"index": 0, "closed": False, "editing": False}
            edited: dict[int, str] = {}
            # a translation or heavy rewrite is unreadable as a diff, so start clean there
            show_changes = similarity(original, options[0]) >= 0.5

            def current() -> str:
                if state["editing"]:
                    edited[state["index"]] = body.get("1.0", "end-1c")
                return edited.get(state["index"], options[state["index"]])

            # header: title, option tabs, model
            bar = tk.Frame(win, bg=p.bg)
            bar.pack(fill="x", padx=20, pady=(16, 10))
            self._label(bar, title, font=self.heading).pack(side="left", padx=(0, 14))
            tabs: list[tk.Label] = []
            if len(options) > 1:
                for i in range(len(options)):
                    tab = self._label(bar, f"  {i + 1}  ", font=self.small, bg=p.row,
                                      fg=p.muted, cursor="hand2", pady=4)
                    tab.pack(side="left", padx=(0, 4))
                    tab.bind("<Button-1>", lambda e, i=i: select(i))
                    tabs.append(tab)
            if model:
                self._label(bar, model, fg=p.muted, font=self.small).pack(side="right")

            # footer: hints + actions (packed before the body so it is never squeezed out)
            foot = tk.Frame(win, bg=p.bg)
            foot.pack(side="bottom", fill="x", padx=20, pady=(8, 16))
            info = tk.Frame(win, bg=p.bg)
            info.pack(side="bottom", fill="x", padx=20)
            stats = self._label(info, "", fg=p.muted, font=self.small, anchor="w")
            stats.pack(side="left")
            mode_hint = self._label(info, "", fg=p.muted, font=self.small, anchor="e")
            mode_hint.pack(side="right")

            body_shell = tk.Frame(win, bg=p.border, padx=1, pady=1)
            body_shell.pack(fill="both", expand=True, padx=20, pady=(0, 6))
            body = tk.Text(body_shell, wrap="word", bg=p.panel, fg=p.fg, insertbackground=p.accent,
                           selectbackground=p.select_bg, selectforeground=p.fg,
                           relief="flat", padx=20, pady=16, borderwidth=0,
                           highlightthickness=0, font=self.body_font,
                           spacing1=3, spacing2=4, spacing3=10, undo=True)
            scroll = tk.Scrollbar(body_shell, command=body.yview, width=10, relief="flat",
                                  borderwidth=0, highlightthickness=0, troughcolor=p.panel,
                                  bg=p.row, activebackground=p.border)
            def autoscroll(first, last):  # show the scrollbar only when the text overflows
                if float(first) <= 0.0 and float(last) >= 1.0:
                    scroll.pack_forget()
                elif not scroll.winfo_ismapped():
                    scroll.pack(side="right", fill="y", before=body)
                scroll.set(first, last)

            body.configure(yscrollcommand=autoscroll)
            body.pack(fill="both", expand=True)
            body.tag_configure("delete", foreground=p.del_fg, background=p.del_bg, overstrike=True)
            body.tag_configure("insert", foreground=p.ins_fg, background=p.ins_bg)
            body.tag_configure("note", foreground=p.muted)

            def close(value):
                if state["closed"]:
                    return
                state["closed"] = True
                try:
                    win.destroy()
                except tk.TclError:
                    pass
                done(value)

            def render():
                candidate = current()
                state["editing"] = False
                body.configure(state="normal")
                body.delete("1.0", "end")
                if candidate.strip() == original.strip():
                    body.insert("end", "No changes suggested for this text.", ("note",))
                elif show_changes:
                    previous = "equal"
                    for op, chunk in word_diff(original, candidate):
                        # keep a visible gap between a struck-out word and its replacement
                        if previous == "delete" and op == "insert" and not chunk[:1].isspace():
                            body.insert("end", " ")
                        body.insert("end", chunk, () if op == "equal" else (op,))
                        previous = op
                else:
                    body.insert("end", candidate)
                    state["editing"] = True  # the clean view is editable
                body.edit_reset()
                if not state["editing"]:
                    body.configure(state="disabled")
                for i, tab in enumerate(tabs):
                    active = i == state["index"]
                    tab.configure(fg=p.accent_fg if active else p.muted,
                                  bg=p.accent if active else p.row)
                stats.configure(text=f"{_words(original)} words before, {_words(candidate)} after")
                mode_hint.configure(
                    text=f"editable · Shift+Enter new line · {_MOD}D changes" if state["editing"]
                    else f"showing changes · {_MOD}D edit")

            def select(i):
                if 0 <= i < len(options) and i != state["index"]:
                    current()  # keep edits to the option we leave
                    state["index"] = i
                    render()

            def toggle_changes(_e=None):
                nonlocal show_changes
                current()
                show_changes = not show_changes
                render()
                return "break"

            def accept(_e=None):
                close(current())
                return "break"

            def copy(_e=None):
                close(Copy(current()))
                return "break"

            def regenerate(_e=None):
                close(REGENERATE)
                return "break"

            if len(options) > 1:
                self._label(foot, f"Alt+1–{len(options)} switch", fg=p.muted,
                            font=self.small).pack(side="left")
            self._button(foot, "Replace", accept, primary=True).pack(side="right")
            self._button(foot, "Cancel", lambda: close(None)).pack(side="right", padx=(8, 0))
            self._button(foot, "Copy", copy).pack(side="right", padx=(8, 0))
            self._button(foot, "Regenerate", regenerate).pack(side="right", padx=(8, 0))

            def on_key(event):
                if event.keysym == "Escape":
                    close(None)
                    return "break"
                if event.keysym in ("Return", "KP_Enter"):
                    return accept()  # Shift+Enter inserts a newline while editing (bound below)
                # digits switch options when the text is not being edited (or with Alt)
                alt = event.state & 0x20000 or event.state & 0x8 and sys.platform != "darwin"
                if event.char.isdigit() and event.char != "0" and (alt or not state["editing"]):
                    select(int(event.char) - 1)
                    return "break"
                return None

            win.bind("<Key>", on_key)
            # Bound on the text widget too: its own class bindings (Ctrl+D deletes a character,
            # Ctrl+Enter inserts a newline) would otherwise run first.
            mod = "Command" if sys.platform == "darwin" else "Control"
            shortcuts = {
                ("d", "D"): toggle_changes, ("r", "R"): regenerate,
                ("Return", "KP_Enter"): accept,
            }
            for keys, handler in shortcuts.items():
                for key in keys:
                    for widget in (body, win):
                        widget.bind(f"<{mod}-{key}>", handler)
            for widget in (body, win):
                widget.bind(f"<{mod}-Shift-C>", copy)
                widget.bind(f"<{mod}-Shift-c>", copy)
            for key in ("Return", "KP_Enter"):
                body.bind(f"<{key}>", accept)

            def newline(_e=None):
                if state["editing"]:
                    body.insert("insert", "\n")
                return "break"

            body.bind("<Shift-Return>", newline)
            win.protocol("WM_DELETE_WINDOW", lambda: close(None))

            # size the window to the text: short selections get a compact window
            width = min(860, max(620, win.winfo_screenwidth() // 2))
            chars_per_line = max(30, (width - 90) // max(1, self.body_font.measure("n")))
            longest = max([original] + list(options), key=len)
            lines = sum(1 + len(par) // chars_per_line for par in longest.split("\n"))
            line_h = self.body_font.metrics("linespace") + 6
            height = min(int(win.winfo_screenheight() * 0.75), max(320, 210 + lines * line_h))
            x = (win.winfo_screenwidth() - width) // 2
            y = (win.winfo_screenheight() - height) // 3
            win.geometry(f"{width}x{height}+{x}+{y}")
            render()
            body.focus_set()
            self._grab_focus(win, grab=False)

        return self.ask(build)
