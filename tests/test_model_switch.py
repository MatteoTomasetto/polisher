from polisher import paths, state
from polisher.config import load_config


def write_config(text: str) -> None:
    paths.config_file().parent.mkdir(parents=True, exist_ok=True)
    paths.config_file().write_text(text, encoding="utf-8")


def test_selection_is_remembered_across_restarts():
    cfg = load_config()
    cfg.select_model("anthropic", "claude-sonnet-5-5")
    again = load_config()
    assert (again.provider, again.model) == ("anthropic", "claude-sonnet-5-5")
    assert again.file_provider == "openrouter"  # config.toml/defaults are untouched


def test_editing_config_toml_overrides_an_old_selection():
    load_config().select_model("anthropic", "claude-opus-5-5")
    write_config('[general]\nprovider = "ollama"\n')
    cfg = load_config()
    assert (cfg.provider, cfg.model) == ("ollama", "llama3.1")


def test_reset_returns_to_config():
    load_config().select_model("ollama", "qwen2.5")
    state.forget_model()
    cfg = load_config()
    assert cfg.provider == "openrouter"


def test_model_choices_lists_usable_providers_current_first(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    cfg = load_config()
    choices = cfg.model_choices({"ollama": ["mistral"]})
    assert choices[0] == (cfg.provider, cfg.model)
    assert ("anthropic", "claude-opus-5-5") in choices
    assert ("ollama", "mistral") in choices          # discovered local model
    assert not any(p == "openai" for p, _ in choices)  # no key -> not offered


def test_state_file_survives_garbage():
    paths.data_dir().mkdir(parents=True, exist_ok=True)
    (paths.data_dir() / "state.json").write_text("{not json", encoding="utf-8")
    assert load_config().provider == "openrouter"
