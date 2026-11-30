import plistlib
import types
from pathlib import Path

from polisher import autostart


def test_linux_install_remove_and_status(monkeypatch, tmp_path):
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.delenv("POLISHER_HOME", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(autostart.shutil, "which", lambda _: "/home/test/.local/bin/polisher")

    target = Path(autostart.install())
    assert target == tmp_path / "config/autostart/polisher.desktop"
    assert autostart.is_installed()
    content = target.read_text()
    assert "Exec=/home/test/.local/bin/polisher run" in content
    assert "X-GNOME-Autostart-enabled=true" in content
    assert autostart.remove()
    assert not autostart.is_installed()
    assert not autostart.remove()


def test_linux_falls_back_to_python_module(monkeypatch, tmp_path):
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(autostart.shutil, "which", lambda _: None)
    # A Linux-style path: the real sys.executable on a Windows runner contains backslashes.
    monkeypatch.setattr(autostart.sys, "executable", "/usr/bin/python3")
    target = Path(autostart.install())
    assert "Exec=/usr/bin/python3 -m polisher run" in target.read_text()


def test_frozen_build_starts_itself(monkeypatch, tmp_path):
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    monkeypatch.setattr(autostart.sys, "frozen", True, raising=False)
    monkeypatch.setattr(autostart.sys, "executable", "/opt/Polisher/polisher")
    assert autostart.command() == ["/opt/Polisher/polisher", "run"]


def test_macos_launch_agent(monkeypatch, tmp_path):
    monkeypatch.setattr(autostart.sys, "platform", "darwin")
    monkeypatch.setattr(autostart.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(autostart.shutil, "which", lambda _: "/usr/local/bin/polisher")

    target = Path(autostart.install())
    assert target == tmp_path / "Library/LaunchAgents/io.github.polisher.plist"
    data = plistlib.loads(target.read_bytes())
    assert data["ProgramArguments"] == ["/usr/local/bin/polisher", "run"]
    assert data["RunAtLoad"] is True
    assert autostart.is_installed()
    assert autostart.remove() and not autostart.is_installed()


def test_windows_run_key(monkeypatch):
    store: dict[str, str] = {}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def query(key, name):
        if name not in store:
            raise OSError("missing")
        return store[name], 1

    def delete(key, name):
        if name not in store:
            raise OSError("missing")
        del store[name]

    fake = types.SimpleNamespace(
        HKEY_CURRENT_USER=1, KEY_SET_VALUE=2, REG_SZ=1,
        CreateKey=lambda *a: Key(), OpenKey=lambda *a: Key(),
        SetValueEx=lambda key, name, _r, _t, value: store.__setitem__(name, value),
        QueryValueEx=query, DeleteValue=delete,
    )
    monkeypatch.setattr(autostart.sys, "platform", "win32")
    monkeypatch.setattr(autostart, "_winreg", lambda: fake)
    monkeypatch.setattr(autostart.shutil, "which",
                        lambda name: r"C:\Py\Scripts\polisherw.exe" if name == "polisherw" else None)

    assert not autostart.is_installed()
    autostart.install()
    assert store["Polisher"] == r"C:\Py\Scripts\polisherw.exe run"
    assert autostart.is_installed()
    assert autostart.remove() and not autostart.is_installed()
