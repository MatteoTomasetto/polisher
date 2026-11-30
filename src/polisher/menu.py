"""Small UI-independent types shared by the app logic and the interface (no tkinter import)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    value: str
    label: str
    submenu: bool = False  # shows a chevron: picking it opens a second step
    hint: str = ""         # optional dimmed text on the right
    separator: bool = False  # draw a divider above this item


@dataclass(frozen=True)
class Copy:
    """Review result: put this text on the clipboard instead of pasting it."""
    text: str


class _Regenerate:
    def __repr__(self) -> str:
        return "REGENERATE"


REGENERATE = _Regenerate()  # review result: ask the model for new suggestions

CUSTOM_PROMPT = "__custom_prompt__"
SWITCH_MODEL = "__model__"
