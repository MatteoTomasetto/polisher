import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from polisher.providers import ProviderError, make_provider


@pytest.fixture
def server():
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.update(path=self.path, headers=dict(self.headers), body=body)
            if self.path == "/v1/messages":
                reply = {"content": [{"type": "text", "text": "anthropic-ok"}]}
            elif self.path.endswith("/chat/completions"):
                reply = {"choices": [{"message": {"content": "openai-ok"}}]}
            elif self.path == "/api/chat":
                reply = {"message": {"content": "ollama-ok"}}
            else:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b"nope")
                return
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", seen
    httpd.shutdown()


def call(provider):
    return provider.complete("SYS", "USER", temperature=0.2, max_tokens=100)


def test_anthropic_shape(server):
    url, seen = server
    p = make_provider("anthropic", {"model": "m", "base_url": url, "api_key": "k"})
    assert call(p) == "anthropic-ok"
    headers = {k.lower(): v for k, v in seen["headers"].items()}
    assert headers.get("x-api-key") == "k" or headers.get("authorization") == "Bearer k"
    assert seen["body"]["system"] == "SYS" and seen["body"]["messages"][0]["content"] == "USER"
    assert seen["body"]["max_tokens"] == 100
    # older model: no effort; never a temperature (current models reject it)
    assert "output_config" not in seen["body"] and "temperature" not in seen["body"]


def test_anthropic_current_models_use_low_effort_and_room_for_thinking(server):
    url, seen = server
    p = make_provider("anthropic", {"model": "claude-haiku-5-5", "base_url": url, "api_key": "k"})
    assert call(p) == "anthropic-ok"
    assert seen["body"]["output_config"] == {"effort": "low"}
    assert seen["body"]["max_tokens"] > 100 and "temperature" not in seen["body"]
    assert "fallbacks" not in seen["body"]


def test_anthropic_fallback_models_send_server_side_fallback(server):
    url, seen = server
    p = make_provider("anthropic", {"model": "claude-sonnet-5-5", "base_url": url, "api_key": "k"})
    assert call(p) == "anthropic-ok"
    headers = {k.lower(): v for k, v in seen["headers"].items()}
    assert seen["body"]["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in headers["anthropic-beta"]


def test_client_is_reused_between_requests(server):
    url, _ = server
    p = make_provider("ollama", {"model": "m", "base_url": url})
    call(p)
    first = p._client_obj
    call(p)
    assert p._client_obj is first


def test_openai_compatible_shape_and_optional_key(server):
    url, seen = server
    p = make_provider("lmstudio", {"kind": "openai", "model": "m", "base_url": url + "/v1"})
    assert call(p) == "openai-ok"  # local servers need no key
    assert "Authorization" not in seen["headers"]
    assert seen["body"]["messages"][0] == {"role": "system", "content": "SYS"}


def test_ollama_shape(server):
    url, seen = server
    p = make_provider("ollama", {"model": "m", "base_url": url})
    assert call(p) == "ollama-ok"
    assert seen["body"]["stream"] is False and seen["body"]["options"]["num_predict"] == 100


def test_missing_key_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("NOPE_KEY", raising=False)
    p = make_provider("anthropic", {"model": "m", "api_key_env": "NOPE_KEY"})
    with pytest.raises(ProviderError, match="NOPE_KEY"):
        call(p)


def test_http_error_and_unreachable(server):
    url, _ = server
    bad = make_provider("anthropic", {"model": "m", "base_url": url + "/wrong", "api_key": "k"})
    with pytest.raises(ProviderError, match="404"):
        call(bad)
    down = make_provider("ollama", {"model": "m", "base_url": "http://127.0.0.1:9"})
    with pytest.raises(ProviderError, match="Cannot reach"):
        call(down)


def test_unknown_provider():
    with pytest.raises(ProviderError):
        make_provider("mystery", {})


def test_openai_compatible_accepts_text_block_content():
    p = make_provider("openrouter", {"kind": "openai", "model": "m", "base_url": "http://example"})
    p._post = lambda *_args, **_kwargs: {
        "choices": [{"message": {"content": [
            {"type": "text", "text": "part one"},
            {"type": "text", "text": " part two"},
        ]}}]
    }
    assert call(p) == "part one part two"


def test_openrouter_401_explains_key_setup(monkeypatch):
    import httpx

    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    response = httpx.Response(401, request=request, text='{"error":"Invalid API key"}')

    def fail(*args, **kwargs):
        raise httpx.HTTPStatusError("unauthorized", request=request, response=response)

    monkeypatch.setattr(httpx.Client, "post", fail)
    p = make_provider("openrouter", {
        "kind": "openai", "model": "openrouter/free",
        "base_url": "https://openrouter.ai/api/v1", "api_key": "bad-key",
    })
    with pytest.raises(ProviderError, match="OpenRouter rejected the API key"):
        call(p)
