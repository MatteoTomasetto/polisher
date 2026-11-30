"""Which drawn icon represents each built-in action (kept free of tkinter imports)."""
from __future__ import annotations

MODE_ICONS = {
    "polish": "sparkle", "rephrase": "swap", "translate": "globe", "compress": "compress",
    "expand": "expand", "synonym": "letters",
}


def mode_icon(key: str) -> str:
    return MODE_ICONS.get(key, "dot")
