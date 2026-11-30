import json
import threading

from polisher import instance, paths


def test_commands_reach_the_running_instance():
    received, event = [], threading.Event()

    def handler(command):
        received.append(command)
        event.set()

    server = instance.Server(handler)
    server.start()
    try:
        assert instance.is_running()
        assert instance.send("menu") == "ok"
        assert event.wait(3)
        assert received == ["menu"]
        assert instance.send("mode:translate") == "ok"
        assert instance.send("rm -rf") == "unknown command"
    finally:
        server.stop()
    assert not instance.is_running()
    assert instance.send("menu") is None


def test_wrong_token_is_rejected():
    server = instance.Server(lambda c: None)
    server.start()
    try:
        info_file = paths.data_dir() / "instance.json"
        info = json.loads(info_file.read_text())
        info["token"] = "forged"
        info_file.write_text(json.dumps(info))
        assert instance.send("quit") == "denied"
    finally:
        server.stop()
