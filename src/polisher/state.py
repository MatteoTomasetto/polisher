"""Choices made at runtime (the active provider/model), remembered across restarts.

They live in a small JSON file next to the history instead of rewriting the user's
config.toml. Each choice also records what config.toml said when it was made: if the user
later edits config.toml, the file wins again, so a hand edit is never silently ignored.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from . import paths


def _file() -> Path:
    return paths.data_dir() / "state.json"


def load() -> dict:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(data: dict) -> None:
    target = _file()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, target)


def remember_model(provider: str, model: str, *, config_provider: str, config_model: str) -> None:
    data = load()
    data["selection"] = {
        "provider": provider, "model": model,
        "config_provider": config_provider, "config_model": config_model,
    }
    save(data)


def forget_model() -> None:
    data = load()
    if data.pop("selection", None) is not None:
        save(data)


def selection(config_provider: str, config_model_for) -> tuple[str, str] | None:
    """The remembered (provider, model), unless config.toml changed since it was chosen.

    config_model_for(provider) returns the model config.toml sets for that provider.
    """
    sel = load().get("selection")
    if not isinstance(sel, dict):
        return None
    provider, model = sel.get("provider"), sel.get("model")
    if not provider or not model:
        return None
    if sel.get("config_provider") != config_provider:
        return None
    if sel.get("config_model") != config_model_for(sel.get("config_provider")):
        return None
    return str(provider), str(model)
