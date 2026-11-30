"""Tk interface: the command-palette menu, busy indicator, status/error popups, the
custom-instruction editor and the review window.

Tk must live on the main thread, so the hotkey worker talks to it through a queue:
ask() runs a builder on the Tk thread and blocks until the window reports a result.

Controls (rows, buttons, keycaps, icons) are drawn on canvases rather than built from
stock Tk widgets: that gives rounded shapes, consistent spacing and the same look on
Linux, Windows and macOS, without relying on glyphs a font may lack.
"""
from __future__ import annotations

import math
import queue
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable
from concurrent.futures import Future
from importlib import resources

from . import fonts
from .diffview import similarity, word_diff
from .menu import BACK, REGENERATE, Copy, Item
from .theme import Palette, palette

__all__ = ["UI", "Item"]

# The bundled Inter font first (see fonts.py), then the platform UI font.
_FONT_CANDIDATES = {
    "win32": (fonts.FAMILY, "Segoe UI Variable Text", "Segoe UI", "Arial"),
    "darwin": (fonts.FAMILY, "SF Pro Text", ".AppleSystemUIFont", "Helvetica Neue"),
    "linux": (fonts.FAMILY, "Cantarell", "Ubuntu", "Noto Sans", "Liberation Sans", "DejaVu Sans"),
}
_MOD = "⌘" if sys.platform == "darwin" else "Ctrl+"  # shortcut modifier shown in hints
_LINUX = sys.platform.startswith("linux")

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


def _rrect(c: tk.Canvas, x1, y1, x2, y2, r, **kw):
    """A rounded rectangle (a smoothed polygon: Tk has no native one)."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
           x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, splinesteps=12, **kw)


def _draw_icon(c: tk.Canvas, name: str, cx: float, cy: float, s: float, color: str, font=None) -> None:
    """Small line icons, s = box size in pixels, centred on (cx, cy)."""
    w = max(1.5, s / 9)
    h = s / 2
    kw = dict(fill=color, width=w, capstyle="round", joinstyle="round")
    arrow = (s / 4, s / 4, s / 9)
    if name == "sparkle":
        pts = []
        for i in range(8):
            a = math.pi / 4 * i - math.pi / 2
            rad = h if i % 2 == 0 else h * 0.3
            pts += [cx + rad * math.cos(a), cy + rad * math.sin(a)]
        c.create_polygon(pts, fill=color, outline=color)
    elif name == "swap":
        c.create_line(cx - h, cy - h * 0.4, cx + h, cy - h * 0.4, arrow="last", arrowshape=arrow, **kw)
        c.create_line(cx + h, cy + h * 0.4, cx - h, cy + h * 0.4, arrow="last", arrowshape=arrow, **kw)
    elif name == "globe":
        c.create_oval(cx - h, cy - h, cx + h, cy + h, outline=color, width=w)
        c.create_oval(cx - h * 0.42, cy - h, cx + h * 0.42, cy + h, outline=color, width=w)
        c.create_line(cx - h, cy, cx + h, cy, **kw)
    elif name == "compress":
        c.create_line(cx - h, cy, cx - w, cy, arrow="last", arrowshape=arrow, **kw)
        c.create_line(cx + h, cy, cx + w, cy, arrow="last", arrowshape=arrow, **kw)
        c.create_line(cx, cy - h, cx, cy + h, **kw)
    elif name == "expand":  # diagonal arrows pointing outwards
        c.create_line(cx + h * 0.15, cy - h * 0.15, cx + h * 0.9, cy - h * 0.9, arrow="last",
                      arrowshape=arrow, **kw)
        c.create_line(cx - h * 0.15, cy + h * 0.15, cx - h * 0.9, cy + h * 0.9, arrow="last",
                      arrowshape=arrow, **kw)
    elif name == "letters":
        c.create_text(cx, cy, text="Aa", fill=color, font=font)
    elif name == "pencil":
        c.create_line(cx - h * 0.8, cy + h * 0.8, cx + h * 0.6, cy - h * 0.6, **kw)
        c.create_line(cx - h * 0.8, cy + h * 0.8, cx - h * 0.45, cy + h * 0.1, **kw)
        c.create_line(cx - h * 0.8, cy + h * 0.8, cx - h * 0.1, cy + h * 0.45, **kw)
        c.create_line(cx + h * 0.35, cy - h * 0.85, cx + h * 0.85, cy - h * 0.35, **kw)
    elif name == "chip":
        _rrect(c, cx - h * 0.7, cy - h * 0.7, cx + h * 0.7, cy + h * 0.7, s / 7, outline=color,
               fill="", width=w)
        for d in (-0.3, 0.3):
            for x1, y1, x2, y2 in ((cx + d * h, cy - h, cx + d * h, cy - h * 0.7),
                                   (cx + d * h, cy + h * 0.7, cx + d * h, cy + h),
                                   (cx - h, cy + d * h, cx - h * 0.7, cy + d * h),
                                   (cx + h * 0.7, cy + d * h, cx + h, cy + d * h)):
                c.create_line(x1, y1, x2, y2, **kw)
    elif name == "chevron-right":
        c.create_line(cx - h * 0.25, cy - h * 0.5, cx + h * 0.25, cy, cx - h * 0.25, cy + h * 0.5, **kw)
    elif name == "chevron-left":
        c.create_line(cx + h * 0.25, cy - h * 0.5, cx - h * 0.25, cy, cx + h * 0.25, cy + h * 0.5, **kw)
    elif name == "check":
        c.create_line(cx - h * 0.6, cy, cx - h * 0.15, cy + h * 0.45, cx + h * 0.65, cy - h * 0.45, **kw)
    elif name == "cross":
        c.create_line(cx - h * 0.5, cy - h * 0.5, cx + h * 0.5, cy + h * 0.5, **kw)
        c.create_line(cx - h * 0.5, cy + h * 0.5, cx + h * 0.5, cy - h * 0.5, **kw)
    elif name == "search":
        r = h * 0.55
        c.create_oval(cx - r - h * 0.15, cy - r - h * 0.15, cx + r - h * 0.15, cy + r - h * 0.15,
                      outline=color, width=w)
        c.create_line(cx + h * 0.3, cy + h * 0.3, cx + h * 0.75, cy + h * 0.75, **kw)
    else:  # neutral dot for custom modes
        r = s / 6
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=color, outline=color)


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
            self.small_bold = tkfont.Font(root=self.root, family=fonts.HEADING_FAMILY, size=base - 2)
        else:
            self.heading = tkfont.Font(root=self.root, family=family, size=base, weight="bold")
            self.small_bold = tkfont.Font(root=self.root, family=family, size=base - 2, weight="bold")
        self.body_font = tkfont.Font(root=self.root, family=family, size=base + 3)
        # One spacing unit derived from the font, so everything scales with DPI and font size.
        self.u = max(4, self.font.metrics("linespace") // 4)
        self._logo = self._load_logo()
        self._jobs: queue.Queue = queue.Queue()
        self._busy: tk.Toplevel | None = None
        self._popups: list[tk.Toplevel] = []
        self.root.after(20, self._pump)

    def _load_logo(self):
        try:
            with resources.as_file(resources.files("polisher").joinpath("assets/icon-64.png")) as path:
                image = tk.PhotoImage(master=self.root, file=str(path))
            factor = max(1, round(64 / (self.u * 5)))
            return image.subsample(factor)
        except Exception:
            return None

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

    # -- windows and focus ------------------------------------------------------
    def _popup_window(self, root, interactive: bool = False) -> tk.Toplevel:
        """A borderless window.

        Passive ones (busy indicator, messages) are unmanaged and never take focus.
        Interactive ones must receive the keyboard and mouse at once. On Linux they are
        normal managed windows without decorations that ask the window manager to activate
        them, which GNOME, KDE and others honour; an unmanaged window would depend on a
        global grab that some desktops refuse (the "click first" problem).
        """
        win = tk.Toplevel(root)
        win.withdraw()
        if interactive and _LINUX:
            try:
                win.attributes("-type", "dialog")
            except tk.TclError:
                pass
        elif interactive and sys.platform == "darwin":
            try:  # a borderless window that can still become the key window
                win.tk.call("::tk::unsupported::MacWindowStyle", "style", win._w, "plain", "none")
            except tk.TclError:
                win.overrideredirect(True)
        else:
            win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=self.p.border)
        win._interactive = interactive  # type: ignore[attr-defined]
        return win

    def _show(self, win: tk.Toplevel, x: int, y: int, *, center: bool = False) -> None:
        """Position (near the pointer, kept on screen) and show a popup window."""
        win.update_idletasks()
        width, height = win.winfo_reqwidth(), win.winfo_reqheight()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        if center:
            x, y = (sw - width) // 2, max(0, (sh - height) // 3)
        elif y + height > sh:  # not enough room below the pointer: open above it
            y = max(0, y - height - 24)
        x = max(0, min(x, sw - width))
        win.geometry(f"+{x}+{y}")
        if win.state() == "withdrawn":
            if getattr(win, "_interactive", False) and _LINUX:
                self._x11_undecorate(win)  # must happen before the window is first shown
            win.deiconify()
            if sys.platform == "win32":
                win.after_idle(lambda: self._round_corners(win))

    @staticmethod
    def _x11_wrapper(win: tk.Toplevel):
        """Tk's own top-level X window (the parent of the widget's window). Not `wm frame`:
        once the window manager has added a frame, that returns the manager's window."""
        from Xlib import display

        d = display.Display()
        return d, d.create_resource_object("window", win.winfo_id()).query_tree().parent

    @classmethod
    def _x11_undecorate(cls, win: tk.Toplevel) -> None:
        """No title bar, not in the taskbar, above other windows. Window managers read these
        hints only when a window is first shown, so this runs before deiconify()."""
        try:
            win.update_idletasks()
            d, wrapper = cls._x11_wrapper(win)
            if wrapper.id == d.screen().root.id:
                raise RuntimeError("no wrapper window yet")
            motif = d.intern_atom("_MOTIF_WM_HINTS")
            wrapper.change_property(motif, motif, 32, [2, 0, 0, 0, 0])  # decorations: none
            atom = d.intern_atom("ATOM")
            states = [d.intern_atom(n) for n in (
                "_NET_WM_STATE_SKIP_TASKBAR", "_NET_WM_STATE_SKIP_PAGER", "_NET_WM_STATE_ABOVE")]
            wrapper.change_property(d.intern_atom("_NET_WM_STATE"), atom, 32, states)
            d.flush()
            d.close()
        except Exception:  # no python-xlib / not X11: fall back to an unmanaged window
            win.overrideredirect(True)

    @classmethod
    def _x11_activate(cls, win: tk.Toplevel) -> bool:
        """Ask the window manager to give this window focus (_NET_ACTIVE_WINDOW, as a pager
        would, which bypasses focus-stealing prevention)."""
        try:
            from Xlib import X, protocol

            d, wrapper = cls._x11_wrapper(win)
            active = d.intern_atom("_NET_ACTIVE_WINDOW")
            ev = protocol.event.ClientMessage(window=wrapper, client_type=active,
                                              data=(32, [2, X.CurrentTime, 0, 0, 0]))
            d.screen().root.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
            d.flush()
            d.close()
            return True
        except Exception:
            return False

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

    def _grab_focus(self, win: tk.Toplevel, grab: bool = True) -> None:
        """Give a freshly shown window the keyboard, retrying while it appears.

        Linux: ask the window manager to activate it; only if it still has no focus after a
        moment, fall back to a global grab (unmanaged windows, window managers without EWMH).
        Windows / macOS: bring the process to the foreground.
        """
        def attempt(final: bool = False) -> None:
            try:
                if not win.winfo_exists():
                    return
                win.lift()
                if sys.platform == "win32":
                    win.focus_force()
                    UI._win_foreground(win)
                elif _LINUX:
                    if not win.overrideredirect():
                        UI._x11_activate(win)
                    win.focus_force()
                    if final and grab and win.focus_displayof() is None:
                        win.grab_set_global()
                else:
                    win.focus_force()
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
        for delay in (10, 80, 200):
            win.after(delay, attempt)
        win.after(450, lambda: attempt(final=True))

    @staticmethod
    def _release(win: tk.Toplevel) -> None:
        try:
            win.grab_release()
            win.destroy()
        except tk.TclError:
            pass

    # -- drawn controls ---------------------------------------------------------
    def _button(self, parent, text: str, command, *, kind: str = "secondary", bg: str | None = None,
                icon: str = "") -> tk.Canvas:
        """Rounded button. kind: primary | secondary | ghost."""
        p, u = self.p, self.u
        bg = bg or p.bg
        fill, fg, hover = {
            "primary": (p.accent, p.accent_fg, p.accent_hover),
            "secondary": (p.tile, p.fg, p.border),
            "ghost": (bg, p.muted, p.tile),
        }[kind]
        isz = self.font.metrics("linespace") * 0.8 if icon else 0
        width = self.font.measure(text) + u * 7 + (isz + u if icon else 0)
        height = self.font.metrics("linespace") + u * 3
        c = tk.Canvas(parent, width=width, height=height, bg=bg, highlightthickness=0, cursor="hand2")
        shape = _rrect(c, 1, 1, width - 1, height - 1, u * 2, fill=fill, outline=fill)
        tx = width / 2 + (isz + u) / 2 if icon else width / 2
        if icon:
            _draw_icon(c, icon, tx - self.font.measure(text) / 2 - u - isz / 2, height / 2, isz, fg)
        c.create_text(tx, height / 2, text=text, fill=fg, font=self.font)
        c.bind("<Enter>", lambda _e: c.itemconfigure(shape, fill=hover, outline=hover))
        c.bind("<Leave>", lambda _e: c.itemconfigure(shape, fill=fill, outline=fill))
        c.bind("<Button-1>", lambda _e: command())
        return c

    def _back_button(self, c: tk.Canvas, size: float, command) -> None:
        """A rounded back arrow in the top-left corner of a header canvas."""
        p, u = self.p, self.u
        hit = _rrect(c, 0, u, size - u, size - u, u * 2, fill=c["bg"], outline=c["bg"])
        _draw_icon(c, "chevron-left", (size - u) / 2, size / 2, u * 4, p.fg)

        def inside(e) -> bool:
            return e.x < size - u

        c.bind("<Button-1>", lambda e: command() if inside(e) else None, add="+")
        c.bind("<Motion>", lambda e: c.itemconfigure(
            hit, **({"fill": p.tile, "outline": p.tile} if inside(e) else {"fill": c["bg"], "outline": c["bg"]})),
            add="+")
        c.configure(cursor="hand2")

    def _keycap(self, parent, key: str, label: str, bg: str) -> tk.Frame:
        """'[Esc] close' style hint with the key drawn as a small rounded cap."""
        p, u = self.p, self.u
        frame = tk.Frame(parent, bg=bg)
        kw = self.small_bold.measure(key) + u * 3
        kh = self.small.metrics("linespace") + u
        c = tk.Canvas(frame, width=kw, height=kh, bg=bg, highlightthickness=0)
        _rrect(c, 1, 1, kw - 1, kh - 1, u, fill=p.tile, outline=p.border)
        c.create_text(kw / 2, kh / 2, text=key, fill=p.muted, font=self.small_bold)
        c.pack(side="left")
        if label:
            tk.Label(frame, text=label, bg=bg, fg=p.subtle, font=self.small, padx=u).pack(side="left")
        return frame

    # -- command-palette menu -------------------------------------------------------
    def pick(self, title: str, items: list[Item], pos: tuple[int, int], *, start: int = 0,
             allow_custom: bool = False, subtitle: str = "", back: bool = False):
        """Show a command-palette menu near pos and return the chosen value.

        Keys: arrows, Enter, digits 1-9, or type to search. With back=True (a submenu),
        Esc / Backspace / Left return BACK instead of closing. Returns None if dismissed.
        With allow_custom, whatever is typed can be chosen as a free-text value.
        """
        p, u = self.p, self.u

        def build(root, done):
            win = self._popup_window(root, interactive=True)
            width = max(u * 92, self.font.measure("M") * 34)
            row_h = self.font.metrics("linespace") + u * 4
            inner = tk.Frame(win, bg=p.bg)
            inner.pack(padx=1, pady=1, fill="both", expand=True)
            state = {"query": "", "index": start, "closed": False, "visible": [], "rows": [],
                     "caret": True}

            def close(value):
                if state["closed"]:
                    return
                state["closed"] = True
                self._release(win)
                done(value)

            # header: logo (or back arrow) + title + subtitle
            head = tk.Canvas(inner, width=width, height=row_h, bg=p.bg, highlightthickness=0)
            head.pack(fill="x", padx=u * 2, pady=(u * 2, 0))
            x = u
            if back:
                self._back_button(head, row_h, lambda: close(BACK))
                x = row_h
            elif self._logo is not None:
                head.create_image(x, row_h / 2, image=self._logo, anchor="w")
                x += self._logo.width() + u * 2
            head.create_text(x, row_h / 2, text=title, fill=p.fg, font=self.heading, anchor="w")
            if subtitle:
                head.create_text(width - u * 5, row_h / 2, text=subtitle, fill=p.subtle,
                                 font=self.small, anchor="e")

            # search field
            field_h = self.font.metrics("linespace") + u * 4
            field = tk.Canvas(inner, width=width, height=field_h, bg=p.bg, highlightthickness=0)
            field.pack(fill="x", padx=u * 2, pady=(u * 2, u * 2))
            fw = width - u * 4
            _rrect(field, 1, 1, fw - 1, field_h - 1, u * 2, fill=p.panel, outline=p.border)
            _draw_icon(field, "search", u * 5, field_h / 2, u * 4, p.subtle)
            placeholder = "Search actions" if not allow_custom else "Search or type your own"
            query_text = field.create_text(u * 9, field_h / 2, text=placeholder, fill=p.subtle,
                                           font=self.font, anchor="w")
            caret = field.create_line(0, 0, 0, 0, fill=p.accent, width=2)

            def paint_field():
                q = state["query"]
                field.itemconfigure(query_text, text=q or placeholder, fill=p.fg if q else p.subtle)
                cx = u * 9 + (self.font.measure(q) + 1 if q else 0)
                half = self.font.metrics("linespace") / 2
                field.coords(caret, cx, field_h / 2 - half, cx, field_h / 2 + half)
                field.itemconfigure(caret, state="normal" if state["caret"] else "hidden")

            def blink():
                if state["closed"]:
                    return
                state["caret"] = not state["caret"]
                paint_field()
                win.after(530, blink)

            tk.Frame(inner, bg=p.border, height=1).pack(fill="x")
            body = tk.Frame(inner, bg=p.bg)
            body.pack(fill="x", padx=u * 2, pady=u * 2)
            tk.Frame(inner, bg=p.border, height=1).pack(fill="x")
            foot = tk.Frame(inner, bg=p.bg)
            foot.pack(fill="x", padx=u * 4, pady=u * 2)
            self._keycap(foot, "Enter", "select", p.bg).pack(side="left")
            self._keycap(foot, "Esc", "back" if back else "close", p.bg).pack(side="left", padx=(u * 3, 0))

            def visible() -> list[Item]:
                q = state["query"].strip().lower()
                if not q:
                    return list(items)
                found = [it for it in items if q in it.label.lower() or q in it.description.lower()]
                # name matches first (prefix before substring), description-only matches last
                found.sort(key=lambda it: (q not in it.label.lower(), not it.label.lower().startswith(q)))
                if allow_custom and not any(it.label.lower() == q for it in found):
                    text = state["query"].strip()
                    found.append(Item(text, f'Use "{text}"', icon="pencil"))
                return found

            def choose(i):
                if 0 <= i < len(state["visible"]):
                    close(state["visible"][i].value)

            def draw_row(c: tk.Canvas, i: int, item: Item, selected: bool):
                c.delete("all")
                rw = width - u * 4
                if selected:
                    _rrect(c, 0, 1, rw, row_h - 1, u * 2, fill=p.sel, outline=p.sel)
                x = u * 3
                has_icons = any(it.icon for it in state["visible"])
                if item.icon:
                    t = row_h - u * 3
                    _rrect(c, x, (row_h - t) / 2, x + t, (row_h + t) / 2, u * 2,
                           fill=p.bg if selected else p.tile, outline="")
                    _draw_icon(c, item.icon, x + t / 2, row_h / 2, t * 0.55,
                               p.accent if selected else p.muted, font=self.small_bold)
                    x += t + u * 3
                elif has_icons:
                    x += row_h - u * 3 + u * 3
                c.create_text(x, row_h / 2, text=item.label, fill=p.fg, font=self.font, anchor="w")
                # right side: check mark, chevron or number keycap
                right = rw - u * 3
                if item.checked:
                    _draw_icon(c, "check", right - u * 2, row_h / 2, u * 4, p.accent)
                    right -= u * 6
                elif item.submenu:
                    _draw_icon(c, "chevron-right", right - u, row_h / 2, u * 4, p.subtle)
                    right -= u * 5
                elif i < 9 and not state["query"]:
                    key = str(i + 1)
                    kw, kh = self.small_bold.measure("8") + u * 3, self.small.metrics("linespace") + u
                    _rrect(c, right - kw, (row_h - kh) / 2, right, (row_h + kh) / 2, u,
                           fill=p.bg if selected else p.tile, outline=p.border)
                    c.create_text(right - kw / 2, row_h / 2, text=key, fill=p.subtle, font=self.small_bold)
                    right -= kw + u * 2
                if item.description:
                    dx = x + self.font.measure(item.label) + u * 3
                    room = right - dx - u * 2
                    text = item.description
                    while text and self.small.measure(text) > room:
                        text = text[:-2].rstrip() + "…" if len(text) > 2 else ""
                    if text:
                        c.create_text(dx, row_h / 2 + 1, text=text, fill=p.subtle, font=self.small,
                                      anchor="w")

            def paint():
                for i, (c, item) in enumerate(state["rows"]):
                    draw_row(c, i, item, i == state["index"])

            def hover(i):
                if i != state["index"]:
                    state["index"] = i
                    paint()

            def render():
                for child in body.winfo_children():
                    child.destroy()
                state["rows"] = []
                state["visible"] = visible()
                state["index"] = max(0, min(state["index"], len(state["visible"]) - 1))
                paint_field()
                if not state["visible"]:
                    tk.Label(body, text="No matching action", bg=p.bg, fg=p.subtle, font=self.font,
                             pady=u * 2).pack(fill="x")
                for i, item in enumerate(state["visible"]):
                    if item.separator and i and not state["query"]:
                        tk.Frame(body, bg=p.border, height=1).pack(fill="x", padx=u * 2, pady=u)
                    c = tk.Canvas(body, width=width - u * 4, height=row_h, bg=p.bg,
                                  highlightthickness=0, cursor="hand2")
                    c.pack(fill="x")
                    c.bind("<Button-1>", lambda e, i=i: choose(i))
                    c.bind("<Motion>", lambda e, i=i: hover(i))
                    state["rows"].append((c, item))
                paint()
                if win.state() == "withdrawn":
                    self._show(win, pos[0], pos[1] + 14)

            def on_key(event):
                key = event.keysym
                state["caret"] = True
                if key == "Escape":
                    close(BACK if back else None)
                elif key in ("Return", "KP_Enter") or (key == "Right" and not state["query"]):
                    choose(state["index"])
                elif key == "Left" and back and not state["query"]:
                    close(BACK)
                elif key == "Down" and state["visible"]:
                    hover((state["index"] + 1) % len(state["visible"]))
                elif key == "Up" and state["visible"]:
                    hover((state["index"] - 1) % len(state["visible"]))
                elif key == "BackSpace":
                    if not state["query"] and back:
                        close(BACK)
                        return
                    state["query"] = state["query"][:-1]
                    render()
                elif event.char and event.char.isdigit() and event.char != "0" and not state["query"]:
                    choose(int(event.char) - 1)
                elif event.char and event.char.isprintable() and (event.char != " " or state["query"]):
                    state["query"] += event.char
                    state["index"] = 0
                    render()

            def on_click(event):  # with a grab, clicks outside the popup arrive here
                inside = (0 <= event.x_root - win.winfo_rootx() < win.winfo_width()
                          and 0 <= event.y_root - win.winfo_rooty() < win.winfo_height())
                if not inside:
                    close(None)

            win.bind("<Key>", on_key)
            win.bind("<Button-1>", on_click, add="+")
            win.after(500, lambda: win.bind(
                "<FocusOut>", lambda e: close(None) if e.widget is win else None))
            win.after(60000, lambda: close(None))  # never leave a stuck popup behind
            render()
            blink()
            self._grab_focus(win)

        return self.ask(build)

    # -- custom instruction -------------------------------------------------------------
    def ask_prompt(self, pos: tuple[int, int], initial: str = "",
                   recent: list[str] | None = None, back: bool = False):
        """An editor for a one-off instruction. Returns the text, BACK or None."""
        p, u = self.p, self.u

        def build(root, done):
            win = self._popup_window(root, interactive=True)
            win.title("Polisher - custom instruction")
            width = max(u * 130, self.font.measure("M") * 46)
            state = {"closed": False}
            panel = tk.Frame(win, bg=p.bg)
            panel.pack(fill="both", expand=True, padx=1, pady=1)

            def close(value):
                if state["closed"]:
                    return
                state["closed"] = True
                self._release(win)
                done(value)

            head_h = self.font.metrics("linespace") + u * 4
            head = tk.Canvas(panel, width=width, height=head_h, bg=p.bg, highlightthickness=0)
            head.pack(fill="x", padx=u * 4, pady=(u * 4, 0))
            x = 0
            if back:
                self._back_button(head, head_h, lambda: close(BACK))
                x = head_h + u
            head.create_text(x, head_h / 2, text="Custom instruction", fill=p.fg, font=self.heading,
                             anchor="w")
            tk.Label(panel, text="Describe what to do with the selected text.", bg=p.bg,
                     fg=p.muted, font=self.font, anchor="w", justify="left",
                     wraplength=width - u * 8).pack(fill="x", padx=u * 4, pady=(u, u * 3))

            shell = tk.Frame(panel, bg=p.border, padx=1, pady=1)
            shell.pack(fill="both", expand=True, padx=u * 4)
            editor = tk.Text(shell, wrap="word", bg=p.panel, fg=p.fg, insertbackground=p.accent,
                             selectbackground=p.select_bg, selectforeground=p.fg,
                             relief="flat", borderwidth=0, highlightthickness=0,
                             font=self.body_font, padx=u * 3, pady=u * 3, undo=True, height=4,
                             width=10)
            editor.pack(fill="both", expand=True)
            if initial:
                editor.insert("1.0", initial)
                editor.tag_add("sel", "1.0", "end-1c")  # typing replaces it

            def use(text):
                editor.delete("1.0", "end")
                editor.insert("1.0", text)
                editor.focus_set()

            if recent:
                tk.Label(panel, text="Recent", bg=p.bg, fg=p.subtle, font=self.small_bold,
                         anchor="w").pack(fill="x", padx=u * 4, pady=(u * 3, u))
                chips = tk.Frame(panel, bg=p.bg)
                chips.pack(fill="x", padx=u * 4)
                used = 0
                for text in recent[:6]:
                    short = text if len(text) <= 32 else text[:30].rstrip() + "…"
                    chip = self._button(chips, short, lambda t=text: use(t), kind="secondary", bg=p.bg)
                    cw = int(chip["width"])
                    if used + cw > width - u * 8:
                        chip.destroy()
                        break
                    chip.pack(side="left", padx=(0, u * 2))
                    used += cw + u * 2

            foot = tk.Frame(panel, bg=p.bg)
            foot.pack(fill="x", padx=u * 4, pady=(u * 4, u * 4))

            def submit(_event=None):
                value = editor.get("1.0", "end-1c").strip()
                if value:
                    close(value)
                else:
                    editor.focus_set()
                return "break"

            self._keycap(foot, f"{_MOD}Enter", "apply", p.bg).pack(side="left")
            self._button(foot, "Apply", submit, kind="primary").pack(side="right")
            if back:
                self._button(foot, "Back", lambda: close(BACK), icon="chevron-left").pack(
                    side="right", padx=(0, u * 2))
            else:
                self._button(foot, "Cancel", lambda: close(None)).pack(side="right", padx=(0, u * 2))
            mod = "Command" if sys.platform == "darwin" else "Control"
            for widget in (editor, win):
                widget.bind(f"<{mod}-Return>", submit)
                widget.bind(f"<{mod}-KP_Enter>", submit)
            win.bind("<Escape>", lambda _e: close(BACK if back else None))
            win.protocol("WM_DELETE_WINDOW", lambda: close(None))
            self._show(win, 0, 0, center=True)
            self._grab_focus(win)
            editor.focus_set()

        return self.ask(build)

    # -- busy indicator, status and errors ------------------------------------------------
    def show_busy(self, message: str, pos: tuple[int, int]) -> None:
        p, u = self.p, self.u

        def build(root, done):
            self._hide_busy()
            win = self._popup_window(root)
            frame = tk.Frame(win, bg=p.bg)
            frame.pack(padx=1, pady=1)
            size = self.font.metrics("linespace")
            canvas = tk.Canvas(frame, width=size, height=size, bg=p.bg, highlightthickness=0)
            canvas.pack(side="left", padx=(u * 3, 0), pady=u * 2)
            canvas.create_oval(2, 2, size - 2, size - 2, outline=p.tile, width=2)
            arc = canvas.create_arc(2, 2, size - 2, size - 2, start=0, extent=90,
                                    style="arc", outline=p.accent, width=2)
            tk.Label(frame, text=message, bg=p.bg, fg=p.fg, font=self.font, padx=u * 2,
                     pady=u * 2).pack(side="left")
            secs = tk.Label(frame, text="", bg=p.bg, fg=p.subtle, font=self.small)
            secs.pack(side="left", padx=(0, u * 3))
            self._busy = win
            self._show(win, pos[0] + 16, pos[1] + 20)
            started = time.monotonic()

            def spin(angle=90):
                if self._busy is not win or not win.winfo_exists():
                    return
                canvas.itemconfigure(arc, start=angle)
                elapsed = time.monotonic() - started
                secs.configure(text=f"{elapsed:.0f}s" if elapsed >= 2 else "")
                win.after(30, spin, (angle - 12) % 360)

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
        p, u = self.p, self.u
        for old in self._popups:  # one message at a time
            try:
                old.destroy()
            except tk.TclError:
                pass
        win = self._popup_window(root)
        self._popups = [win]
        panel = tk.Frame(win, bg=p.bg)
        panel.pack(padx=1, pady=1)
        color = {"ok": p.ok, "error": p.error}.get(kind, p.accent)
        row = tk.Frame(panel, bg=p.bg)
        row.pack(fill="x", padx=u * 3, pady=(u * 2, u * 2 if kind != "error" else u))
        size = self.font.metrics("linespace")
        icon = tk.Canvas(row, width=size, height=size, bg=p.bg, highlightthickness=0)
        icon.pack(side="left", anchor="n")
        icon.create_oval(1, 1, size - 1, size - 1, fill=color, outline=color)
        mark = p.bg
        if kind == "ok":
            _draw_icon(icon, "check", size / 2, size / 2, size * 0.75, mark)
        elif kind == "error":
            _draw_icon(icon, "cross", size / 2, size / 2, size * 0.75, mark)
        else:
            icon.create_oval(size * 0.4, size * 0.4, size * 0.6, size * 0.6, fill=mark, outline=mark)
        tk.Label(row, text=message, bg=p.bg, fg=p.fg, font=self.font, wraplength=u * 100,
                 justify="left", anchor="w", padx=u * 2).pack(side="left", fill="x")
        if kind == "error":
            tk.Label(panel, text="Click or press Esc to dismiss", bg=p.bg, fg=p.subtle,
                     font=self.small, anchor="e", padx=u * 3).pack(fill="x", pady=(0, u * 2))

        def close(_event=None):
            if win.winfo_exists():
                win.destroy()

        win.bind("<Button-1>", close)
        win.bind("<Escape>", close)
        if pos is None:
            self._show(win, win.winfo_screenwidth(), win.winfo_screenheight() - 90)
        else:
            self._show(win, pos[0] + 16, pos[1] + 20)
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
    def review(self, original: str, options: list[str], title: str, *, back: bool = False, **_ignored):
        """Let the user compare suggestions with the original.

        Returns the text to paste (possibly edited), Copy(text), REGENERATE, BACK or None.
        """
        p, u = self.p, self.u

        def build(root, done):
            win = tk.Toplevel(root)
            win.withdraw()
            win.title(f"Polisher - {title}")
            win.configure(bg=p.bg)
            win.attributes("-topmost", True)
            win.minsize(u * 130, u * 75)

            state = {"index": 0, "closed": False, "editing": False}
            edited: dict[int, str] = {}
            # a translation or heavy rewrite is unreadable as a diff, so start clean there
            show_changes = similarity(original, options[0]) >= 0.5

            def current() -> str:
                if state["editing"]:
                    edited[state["index"]] = body.get("1.0", "end-1c")
                return edited.get(state["index"], options[state["index"]])

            def close(value):
                if state["closed"]:
                    return
                state["closed"] = True
                try:
                    win.destroy()
                except tk.TclError:
                    pass
                done(value)

            # header: title on the left, segmented option switcher and view toggle on the right
            bar = tk.Frame(win, bg=p.bg)
            bar.pack(fill="x", padx=u * 5, pady=(u * 4, u * 3))
            tk.Label(bar, text=title, bg=p.bg, fg=p.fg, font=self.heading).pack(side="left")

            seg_h = self.small.metrics("linespace") + u * 2
            segments = tk.Canvas(bar, height=seg_h, bg=p.bg, highlightthickness=0)

            def paint_segments():
                segments.delete("all")
                if len(options) < 2:
                    return
                labels = [f"Option {i + 1}" for i in range(len(options))]
                widths = [self.small_bold.measure(t) + u * 5 for t in labels]
                total = sum(widths) + 4
                segments.configure(width=total)
                _rrect(segments, 0, 0, total, seg_h, u * 2, fill=p.tile, outline=p.tile)
                x = 2
                for i, (label, w) in enumerate(zip(labels, widths, strict=True)):
                    active = i == state["index"]
                    tag = f"seg{i}"
                    if active:
                        _rrect(segments, x, 2, x + w, seg_h - 2, u * 2 - 1, fill=p.bg, outline=p.border,
                               tags=(tag,))
                    else:
                        segments.create_rectangle(x, 2, x + w, seg_h - 2, fill=p.tile, outline="",
                                                  tags=(tag,))
                    segments.create_text(x + w / 2, seg_h / 2, text=label, tags=(tag,),
                                         fill=p.fg if active else p.muted,
                                         font=self.small_bold if active else self.small)
                    segments.tag_bind(tag, "<Button-1>", lambda e, i=i: select(i))
                    x += w

            segments.pack(side="right")

            # footer (packed before the body so it is never squeezed out)
            foot = tk.Frame(win, bg=p.bg)
            foot.pack(side="bottom", fill="x", padx=u * 5, pady=(u * 2, u * 4))
            info = tk.Frame(win, bg=p.bg)
            info.pack(side="bottom", fill="x", padx=u * 5)
            stats = tk.Label(info, text="", bg=p.bg, fg=p.subtle, font=self.small, anchor="w")
            stats.pack(side="left")
            mode_hint = tk.Label(info, text="", bg=p.bg, fg=p.subtle, font=self.small, anchor="e",
                                 cursor="hand2")
            mode_hint.pack(side="right")

            body_shell = tk.Frame(win, bg=p.border, padx=1, pady=1)
            body_shell.pack(fill="both", expand=True, padx=u * 5, pady=(0, u * 2))
            body = tk.Text(body_shell, wrap="word", bg=p.panel, fg=p.fg, insertbackground=p.accent,
                           selectbackground=p.select_bg, selectforeground=p.fg,
                           relief="flat", padx=u * 5, pady=u * 4, borderwidth=0,
                           highlightthickness=0, font=self.body_font,
                           spacing1=3, spacing2=5, spacing3=10, undo=True, width=10, height=4)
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
                paint_segments()
                stats.configure(text=f"{_words(original)} words before, {_words(candidate)} after")
                mode_hint.configure(
                    text=f"Editable  ·  {_MOD}D show changes" if state["editing"]
                    else f"Showing changes  ·  {_MOD}D edit text")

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

            mode_hint.bind("<Button-1>", toggle_changes)
            if back:
                self._button(foot, "Back", lambda: close(BACK), kind="ghost",
                             icon="chevron-left").pack(side="left")
            self._button(foot, "Replace", accept, kind="primary").pack(side="right")
            self._button(foot, "Copy", copy).pack(side="right", padx=(0, u * 2))
            self._button(foot, "Regenerate", regenerate).pack(side="right", padx=(0, u * 2))
            self._button(foot, "Cancel", lambda: close(None), kind="ghost").pack(
                side="right", padx=(0, u * 2))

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
            width = min(u * 220, max(u * 150, win.winfo_screenwidth() // 2))
            chars_per_line = max(30, (width - u * 22) // max(1, self.body_font.measure("n")))
            longest = max([original] + list(options), key=len)
            lines = sum(1 + len(par) // chars_per_line for par in longest.split("\n"))
            line_h = self.body_font.metrics("linespace") + 8
            height = min(int(win.winfo_screenheight() * 0.75), max(u * 80, u * 50 + lines * line_h))
            x = (win.winfo_screenwidth() - width) // 2
            y = max(0, (win.winfo_screenheight() - height) // 3)
            win.geometry(f"{width}x{height}+{x}+{y}")
            render()
            win.deiconify()
            body.focus_set()
            self._grab_focus(win, grab=False)

        return self.ask(build)
