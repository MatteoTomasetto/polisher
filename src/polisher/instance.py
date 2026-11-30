"""One running Polisher per user, and a tiny local control channel.

The running app listens on 127.0.0.1 (random port) and writes the port plus a random token
to a file only the user can read. `polisher trigger menu` connects and sends the token and a
command, which lets desktop-environment shortcuts drive Polisher. That is the reliable way
to use it on Wayland, where applications cannot register global hotkeys themselves.
"""
from __future__ import annotations

import json
import os
import secrets
import socket
import socketserver
import threading
from collections.abc import Callable
from pathlib import Path

from . import paths

COMMANDS = ("quick", "menu", "quit", "ping")


def _file() -> Path:
    return paths.data_dir() / "instance.json"


def _read() -> dict | None:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def send(command: str, timeout: float = 2.0) -> str | None:
    """Send a command to the running instance. Returns its reply, or None if none runs."""
    info = _read()
    if not info:
        return None
    try:
        with socket.create_connection(("127.0.0.1", int(info["port"])), timeout=timeout) as conn:
            conn.sendall(f"{info['token']} {command}\n".encode())
            conn.shutdown(socket.SHUT_WR)
            return conn.recv(256).decode(errors="replace").strip() or "ok"
    except (OSError, KeyError, ValueError):
        return None


def is_running() -> bool:
    return send("ping", timeout=1.0) == "pong"


class Server:
    """Accepts commands from `polisher trigger`; handler(command) runs on a worker thread."""

    def __init__(self, handler: Callable[[str], None]):
        self.token = secrets.token_hex(16)
        token, outer = self.token, self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                line = self.rfile.readline(512).decode(errors="replace").strip()
                given, _, command = line.partition(" ")
                if not secrets.compare_digest(given, token):
                    self.wfile.write(b"denied\n")
                    return
                if command == "ping":
                    self.wfile.write(b"pong\n")
                    return
                if command not in COMMANDS and not command.startswith("mode:"):
                    self.wfile.write(b"unknown command\n")
                    return
                self.wfile.write(b"ok\n")
                threading.Thread(target=outer.handler, args=(command,), daemon=True).start()

        self.handler = handler
        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True

    def start(self) -> None:
        target = _file()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        # Created with owner-only permissions: the token authorises commands.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"port": self._server.server_address[1], "token": self.token,
                       "pid": os.getpid()}, fh)
        os.replace(tmp, target)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        info = _read()
        if info and info.get("token") == self.token:
            try:
                _file().unlink()
            except OSError:
                pass
