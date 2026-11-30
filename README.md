# Polisher

Select text in any application, press a hotkey, and let an LLM **polish**, **rephrase**,
**translate**, **compress** or **expand** it. The result is pasted back in place, so it works
in browsers, email clients, Word, Overleaf, IDEs and terminals alike. Your app's undo
(`Ctrl+Z` / `Cmd+Z`) reverts a replacement.

Polisher runs in the background with an icon in the system tray (Windows, Linux) or menu bar
(macOS), and works with OpenRouter (free models), Anthropic Claude, OpenAI, any
OpenAI-compatible server, and local models through Ollama.

## Quick start

| Shortcut | Action |
| --- | --- |
| `Ctrl+Alt+P` | **Polish** the selection (medium intensity), replaced right away. |
| `Ctrl+Alt+M` | Open the **menu**: every action, a custom instruction, and the model switcher. |

The same shortcuts are used on Windows, macOS and Linux and can be changed in the config.

1. **Select** some text.
2. Press **`Ctrl+Alt+M`** and pick an action. Arrow keys, a digit, or typing to filter all
   work. Actions with options (Polish → light/medium/hard, Rephrase → tone, Translate →
   language) open a second step, where you can also type your own value, e.g. a language
   that is not listed. **Esc**, **Backspace** or the back arrow return to the previous step.
3. **Review** the suggestions:

   | Key | In the review window |
   | --- | --- |
   | `Enter` | Replace the selection with this version |
   | `1`–`3` | Switch between suggestions |
   | `Ctrl+D` (`⌘D`) | Toggle between showing the changes and an **editable** clean text |
   | `Ctrl+R` (`⌘R`) | **Regenerate** suggestions |
   | `Ctrl+Shift+C` | **Copy** the result instead of pasting it |
   | `Esc` | Cancel, keep the original (the **Back** button returns to the menu) |

## Install

### Standalone app (no Python required)

Download the file for your system from the
[Releases page](https://github.com/MatteoTomasetto/polisher/releases):

- **Windows:** `Polisher-windows-x64.zip`. Unzip anywhere (e.g. `%LOCALAPPDATA%\Polisher`) and
  run `Polisher.exe`. No console window appears; Polisher lives in the tray.
- **macOS:** `Polisher-macos-arm64.zip` (Apple silicon) or `Polisher-macos-x64.zip` (Intel).
  Unzip and move `Polisher.app` to Applications. The app is not notarised yet, so the first
  time **right-click → Open** (or run `xattr -dr com.apple.quarantine /Applications/Polisher.app`).
  Then grant the permissions below.
- **Linux:** `Polisher-linux-x64.tar.gz`. Extract and run `Polisher/polisher`. Install
  `xclip` and `xdotool` (`sudo apt install xclip xdotool`).

The bundled executable accepts the same commands as `polisher` below
(e.g. `Polisher.exe doctor`, `Polisher.app/Contents/MacOS/Polisher model`).

### With pipx (one command)

**Requires Python 3.11 or newer.** Check with `python3 --version` (`py --version` on
Windows). Then install with:

```bash
pipx install --python python3.12 git+https://github.com/MatteoTomasetto/polisher
```

Replace `python3.12` with any Python 3.11+ you have (`python3.11`, `python3.13`…; on
Windows write just the version, e.g. `--python 3.12`). Naming it explicitly matters: without
it pipx may pick an older default Python and the install fails with
*"requires a different Python"*. If no Python 3.11+ is installed, add
`--fetch-missing-python` and pipx downloads one for Polisher.

One-time setup before the command above:

- **Linux (Debian/Ubuntu):** `sudo apt install pipx python3-tk xclip xdotool`, then
  `pipx ensurepath` and open a new terminal.
- **macOS:** `brew install pipx python@3.12 python-tk@3.12`, then `pipx ensurepath`.
- **Windows:** install Python from [python.org](https://www.python.org/downloads/) (it
  includes everything needed), then `py -m pip install --user pipx` and `py -m pipx ensurepath`,
  and open a new terminal.

Update with `pipx upgrade polisher`; remove with `pipx uninstall polisher`.

### First run

```bash
polisher init     # write the config file and start Polisher at every login
polisher          # start it now
```

`polisher init` registers start-at-login on all three systems: an XDG autostart entry on
Linux, a per-user `Run` registry entry on Windows, and a LaunchAgent on macOS. Toggle it
from the tray icon or with `polisher autostart install|remove|status`.

## Choosing a provider and model

Open the configuration with **tray icon → Open configuration** (or `polisher config-path`)
and add an API key. The default provider is OpenRouter's free-model router:

```toml
[general]
provider = "openrouter"

[providers.openrouter]
kind = "openai"
model = "openrouter/free"
base_url = "https://openrouter.ai/api/v1"
api_key = "sk-or-v1-YOUR-KEY"      # or set OPENROUTER_API_KEY
```

**Switching models** does not require editing the file. Use any of:

- **Menu → Change model** (`Ctrl+Alt+M`, then choose *Change model*). It lists the models of every provider
  you have a key for, every model you have pulled in Ollama, and accepts any model ID you type.
- **Tray icon → Model**.
- `polisher model` to list the choices, `polisher model anthropic:claude-sonnet-5-5` to switch,
  and `polisher model --reset` to go back to the config file.

Your choice is remembered across restarts. If you later change `provider`/`model` in
`config.toml`, the file wins again.

<details>
<summary><b>Anthropic Claude</b> (paid API, billed separately from Claude.ai plans)</summary>

Create a key in the [Anthropic Console](https://console.anthropic.com/), then:

```toml
[general]
provider = "anthropic"

[providers.anthropic]
model = "claude-haiku-5-5"   # fastest and cheapest; claude-sonnet-5-5 / claude-opus-5-5 for harder rewrites
api_key_env = "ANTHROPIC_API_KEY"
# api_key = "sk-ant-..."     # alternatively, in this (private) file
# effort = "low"             # default; raise to "medium" for deeper rewrites at some latency cost
```

Polisher uses the official `anthropic` SDK and asks current models for **low effort**, which
keeps edits fast. For Claude Opus 5.5 and Sonnet 5.5 it also enables Anthropic's server-side
fallback: if the model declines a request, a fallback model completes it in the same call.
Disable this with `fallbacks = false`. See Anthropic's
[model list](https://docs.anthropic.com/en/docs/about-claude/models) for current IDs.
</details>

<details>
<summary><b>OpenAI</b> (paid API; a ChatGPT subscription does not include API credits)</summary>

```toml
[general]
provider = "openai"

[providers.openai]
model = "gpt-4.1-mini"
base_url = "https://api.openai.com/v1"
api_key_env = "OPENAI_API_KEY"
```

Any OpenAI-compatible server (LM Studio, vLLM, a hosted gateway) works with its own
section: `kind = "openai"`, `base_url`, `model` and an optional key.
</details>

<details>
<summary><b>Ollama</b> (local and private, no API key)</summary>

Install [Ollama](https://ollama.com), pull a model (`ollama pull llama3.1`), and set
`provider = "ollama"`. Your text never leaves your machine. Polisher keeps the model loaded
between requests (`keep_alive = "30m"`) and loads it when you press the hotkey, so the first
edit is not slowed down by a cold start.
</details>

API keys are secrets: prefer environment variables or keep `config.toml` private. Desktop
launchers do not always inherit variables exported in a terminal, so putting the key in the
config file is often simpler.

## Platform notes

**Windows.** Shortcuts use a low-level keyboard hook, so `Ctrl+Alt+P` never reaches the
application underneath. Applications running as administrator only accept pastes from an
elevated Polisher.

**macOS.** Allow Polisher (or the terminal you start it from) under **System Settings → Privacy
& Security → Accessibility** and **Input Monitoring**, then restart it. macOS also asks once
for permission to control *System Events*, which Polisher uses to find the frontmost app.

**Linux (X11).** Fully supported. `xclip` provides the clipboard and `xdotool` refocuses the
original window and enables per-app profiles.

**Linux (Wayland).** Compositors do not let applications register global hotkeys, so
bind Polisher to shortcuts in your desktop settings instead (GNOME: *Settings → Keyboard →
Custom Shortcuts*; KDE: *Shortcuts → Custom*):

```bash
polisher trigger quick      # e.g. on Ctrl+Alt+P
polisher trigger menu       # e.g. on Ctrl+Alt+M
polisher trigger translate  # any mode by name
```

Install `wl-clipboard`. For automatic pasting also install `wtype` (Sway, Hyprland and other
wlroots desktops) or `ydotool` (any compositor). Without them Polisher reads the highlighted
text directly and leaves the result on the clipboard ("press Ctrl+V to paste").

## Configuration

```toml
[general]
provider = "openrouter"
default_mode = "polish"     # what the quick hotkey runs
quick_suggestions = 1       # results for the quick hotkey...
quick_preview = false       # ...replaced right away (true: show the review window)
suggestions = 3             # suggestions in the menu workflow
preview = true              # review window after menu actions
latex_aware = "auto"        # auto | always | never
history = true              # local log of originals (polisher history)
theme = "auto"              # auto (follow the OS) | light | dark
tray = true                 # tray / menu-bar icon

[hotkeys]
polish = "ctrl+alt+p"       # "" disables a shortcut
menu = "ctrl+alt+m"
```

**Per-application profiles** override any `[general]` setting based on the window title or
process name, the first match winning. Overleaf and `.tex` windows already get
`latex_aware = "always"`.

```toml
[[profiles]]
name = "Terminal"
match_app = "gnome-terminal|WindowsTerminal|iTerm"
provider = "ollama"
```

**Custom modes** need only a prompt; add a hotkey to skip the menu:

```toml
[modes.casual_email]
label = "Casual email"
prompt = "Rewrite as a friendly, concise email. Keep every fact."
hotkey = "ctrl+alt+e"
```

For one-off requests use **Custom instruction** in the menu; your recent instructions are
offered as one-click chips.

**LaTeX.** Commands, math, environments, citations, references and comments are replaced by
placeholders before the text reaches the model and restored afterwards. A suggestion that
drops a placeholder is rejected and retried, so formulas cannot be damaged.

**Presets** add reusable modes and profiles (never providers, keys or URLs):
`polisher presets add presets/academic-writing.toml`. Examples for academic writing, email
and translation are in `presets/`.

## Commands

| Command | Purpose |
| --- | --- |
| `polisher` / `polisher run` | Start the background app (`--no-tray` to hide the icon). |
| `polisher quit` | Stop the running app. |
| `polisher trigger [menu\|quick\|MODE]` | Act on the selection in the running app (for desktop shortcuts). |
| `polisher model [PROVIDER:MODEL] [--reset]` | Show or switch the model. |
| `polisher init` | Create the config and enable start at login (`--no-autostart` to skip). |
| `polisher autostart [status\|install\|remove]` | Manage start at login. |
| `polisher doctor [--ping]` | Check dependencies, permissions, configuration and API key; `--ping` sends a test request. |
| `polisher test "text" --mode polish --choice hard` | Run a mode from the terminal. |
| `polisher modes` | List modes and their choices. |
| `polisher history [--restore ID] [--clear]` | Show recent edits, copy an original back, or clear the log. |
| `polisher config-path` | Print the config file location. |

## Troubleshooting

Run `polisher doctor --ping` first. It checks the clipboard, keyboard hooks, permissions,
config and API key, then times a real request.

- **Nothing happens:** check that text is selected and that Polisher is running (tray icon,
  or `polisher doctor`). Only one instance runs at a time.
- **An error popup appears:** it states the reason (rejected key, unknown model, timeout…).
  A 401 means the key was rejected.
- **The result is not pasted:** use **Copy** in the review window and paste manually. On Wayland
  see the platform notes above.
- **A replacement landed in the wrong place:** undo with `Ctrl+Z` / `Cmd+Z`.
  `polisher history --restore ID` copies any earlier original back to the clipboard.

## Privacy

Selected text is sent only to the provider you configure; hosted providers process it
under their own terms. Use Ollama to keep everything local. History is stored locally
(`history = false` disables it).

## Development

```bash
python -m pip install -e ".[dev]"
ruff check src tests
pytest
```

`tests/manual/smoke_x11.py` drives the real clipboard and keyboard path against a fake editor
(run it under `xvfb-run` with a window manager such as openbox).

To build the standalone app locally run `pip install -e ".[build]"`,
`python packaging/make_icons.py`, then `pyinstaller packaging/polisher.spec`. Pushing a tag
such as `v0.2.0` makes the `release` workflow build Windows, macOS and Linux apps and attach
them to a GitHub release.

## License

MIT
