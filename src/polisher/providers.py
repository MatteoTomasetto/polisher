"""LLM back-ends: Anthropic (official SDK), OpenAI-compatible (OpenAI, OpenRouter, LM Studio...)
and Ollama.

Every provider keeps one long-lived HTTP client, so consecutive requests reuse the same TLS
connection, and offers prewarm(): the app calls it in the background as soon as a hotkey is
pressed, so the connection is usually open by the time the user has picked an action.
"""
from __future__ import annotations

import os
import re
import threading

import httpx

# Idle connections are kept this long. httpx's default (5 s) is shorter than the time a user
# typically spends in the menu, which would throw the pre-warmed connection away.
_KEEPALIVE = 90.0


class ProviderError(Exception):
    pass


class Provider:
    name = "provider"
    default_base = ""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._lock = threading.Lock()
        self._client_obj = None

    # -- public API ------------------------------------------------------------------
    @property
    def model(self) -> str:
        return str(self.cfg.get("model", ""))

    def complete(self, system: str, user: str, *, temperature: float, max_tokens: int) -> str:
        raise NotImplementedError

    def prewarm(self) -> None:
        """Open the connection ahead of time. Never raises."""
        try:
            self._http().head(self.base_url, timeout=4.0)
        except Exception:
            pass

    def list_models(self) -> list[str]:
        """Models the server reports as available (only where that is cheap). Never raises."""
        return []

    def close(self) -> None:
        client, self._client_obj = self._client_obj, None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    # -- helpers ---------------------------------------------------------------------
    @property
    def base_url(self) -> str:
        return str(self.cfg.get("base_url") or self.default_base).rstrip("/")

    @property
    def timeout(self) -> float:
        return float(self.cfg.get("timeout", 60))

    def _http(self) -> httpx.Client:
        with self._lock:
            if self._client_obj is None:
                self._client_obj = httpx.Client(
                    timeout=self.timeout,
                    limits=httpx.Limits(keepalive_expiry=_KEEPALIVE),
                )
            return self._client_obj

    def _api_key(self) -> str:
        key = self.cfg.get("api_key")
        if not key:
            env = self.cfg.get("api_key_env", "")
            key = os.environ.get(env, "") if env else ""
        if not key:
            raise ProviderError(
                f"No API key for {self.name}. Set the {self.cfg.get('api_key_env', 'API key')} "
                "environment variable or 'api_key' in config.toml."
            )
        return key

    def _post(self, url: str, headers: dict, payload: dict) -> dict:
        try:
            response = self._http().post(url, headers=headers, json=payload, timeout=self.timeout)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            body = exc.response.text[:500]
            if self.name == "openrouter" and exc.response.status_code == 401:
                raise ProviderError(
                    "OpenRouter rejected the API key (HTTP 401). Check that your config.toml "
                    "[providers.openrouter] section contains the current key as api_key = "
                    '"sk-or-v1-..."' + " OR that OPENROUTER_API_KEY is set in the environment "
                    "of the process that launches Polisher. If the key was revoked or copied "
                    "incorrectly, create a new one at openrouter.ai/keys. "
                    f"Provider response: {body}"
                ) from exc
            raise ProviderError(f"{self.name} returned {exc.response.status_code}: {body}") from exc
        except httpx.ConnectError as exc:
            raise ProviderError(f"Cannot reach {url}. Is the server running?") from exc
        except httpx.TimeoutException as exc:
            raise ProviderError(f"{self.name} timed out. Try again or use a faster model.") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ProviderError(f"{self.name} request failed: {exc}") from exc


# -- Anthropic -----------------------------------------------------------------------------

# Current Claude models think adaptively and accept `output_config.effort`; low effort keeps
# a quick text edit fast. Older models (e.g. Haiku 4.5) reject the parameter.
_EFFORT_MODELS = re.compile(
    r"claude-(fable|mythos)|claude-(opus|sonnet|haiku)-5|claude-opus-4-[5-8]|claude-sonnet-4-6"
)
# Models that decline some requests (stop_reason "refusal") and support a server-side
# fallback model, so the edit still completes.
_FALLBACK_MODELS = re.compile(r"claude-(fable-5|opus-5|sonnet-5-5)")
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider(Provider):
    name = "anthropic"
    default_base = "https://api.anthropic.com"

    def _sdk(self):
        """The anthropic SDK is imported lazily: it takes about a second to load."""
        with self._lock:
            if self._client_obj is None:
                import anthropic
                import httpx2

                self._client_obj = anthropic.Anthropic(
                    api_key=self._api_key(),
                    base_url=self.base_url,
                    timeout=self.timeout,
                    max_retries=int(self.cfg.get("max_retries", 2)),
                    http_client=anthropic.DefaultHttpxClient(
                        limits=httpx2.Limits(
                            max_connections=10, max_keepalive_connections=5,
                            keepalive_expiry=_KEEPALIVE,
                        ),
                    ),
                )
            return self._client_obj

    def prewarm(self) -> None:
        try:
            client = self._sdk()
            client._client.head(self.base_url, timeout=4.0)  # underlying httpx2 client
        except Exception:
            pass

    def list_models(self) -> list[str]:
        try:
            return [m.id for m in self._sdk().models.list(limit=50)]
        except Exception:
            return []

    def complete(self, system, user, *, temperature, max_tokens):
        # temperature is intentionally not sent: current Claude models reject non-default
        # sampling parameters. Diversity between options comes from the prompt instead.
        import anthropic

        model = self.model
        effort = str(self.cfg.get("effort", "low"))
        params: dict = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        if effort and _EFFORT_MODELS.search(model):
            params["output_config"] = {"effort": effort}
            # thinking tokens count towards max_tokens; leave room so the edit is not cut off
            params["max_tokens"] = max_tokens + 4096
        try:
            client = self._sdk()
            if _FALLBACK_MODELS.search(model) and self.cfg.get("fallbacks", True):
                response = client.beta.messages.create(
                    betas=[_FALLBACK_BETA], fallbacks="default", **params
                )
            else:
                response = client.messages.create(**params)
        except ProviderError:
            raise
        except anthropic.AuthenticationError as exc:
            raise ProviderError(
                "Anthropic rejected the API key (HTTP 401). Check ANTHROPIC_API_KEY or "
                "api_key in config.toml."
            ) from exc
        except anthropic.NotFoundError as exc:
            raise ProviderError(
                f"anthropic returned 404: model '{model}' or endpoint not found. {exc.message}"
            ) from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("Anthropic rate limit reached (HTTP 429). Wait a moment and retry.") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"anthropic returned {exc.status_code}: {exc.message}"[:600]) from exc
        except anthropic.APITimeoutError as exc:
            raise ProviderError("anthropic timed out. Try again or use a faster model.") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError(f"Cannot reach {self.base_url}. Check your connection.") from exc

        if response.stop_reason == "refusal":
            raise ProviderError("The model declined to edit this text. Try another model.")
        text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
        if response.stop_reason == "max_tokens" and text:
            raise ProviderError("The response was cut off (max_tokens). Select less text.")
        return text


# -- OpenAI-compatible ---------------------------------------------------------------------

class OpenAIProvider(Provider):
    name = "openai"
    default_base = "https://api.openai.com/v1"

    def _headers(self) -> dict:
        headers = {"content-type": "application/json"}
        if self.cfg.get("api_key") or self.cfg.get("api_key_env"):
            try:
                headers["Authorization"] = f"Bearer {self._api_key()}"
            except ProviderError:
                if "api.openai.com" in self.base_url:
                    raise  # real OpenAI needs a key; local servers often don't
        return headers

    def complete(self, system, user, *, temperature, max_tokens):
        data = self._post(
            f"{self.base_url}/chat/completions",
            self._headers(),
            {
                "model": self.model,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
        )
        try:
            content = data["choices"][0]["message"]["content"]
            # Some OpenAI-compatible providers return content as a list of text
            # blocks instead of a plain string.
            if isinstance(content, list):
                content = "".join(
                    block.get("text", "") for block in content
                    if isinstance(block, dict) and block.get("type", "text") == "text"
                )
            return content or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"Unexpected response from {self.name}: {str(data)[:200]}") from exc


# -- Ollama --------------------------------------------------------------------------------

class OllamaProvider(Provider):
    name = "ollama"
    default_base = "http://localhost:11434"

    def list_models(self) -> list[str]:
        try:
            response = self._http().get(f"{self.base_url}/api/tags", timeout=1.5)
            response.raise_for_status()
            return sorted(m["name"] for m in response.json().get("models", []))
        except Exception:
            return []

    def complete(self, system, user, *, temperature, max_tokens):
        data = self._post(
            f"{self.base_url}/api/chat",
            {"content-type": "application/json"},
            {
                "model": self.model,
                "stream": False,
                "keep_alive": self.cfg.get("keep_alive", "30m"),  # keep the model in memory
                "options": {"temperature": temperature, "num_predict": max_tokens},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
        )
        try:
            return data["message"]["content"]
        except (KeyError, TypeError) as exc:
            raise ProviderError(f"Unexpected response from ollama: {str(data)[:200]}") from exc

    def prewarm(self) -> None:
        """Load the model into memory (an empty generate request), not just the connection."""
        try:
            self._http().post(
                f"{self.base_url}/api/generate",
                json={"model": self.model, "keep_alive": self.cfg.get("keep_alive", "30m")},
                timeout=30.0,
            )
        except Exception:
            pass


_KINDS = {"anthropic": AnthropicProvider, "openai": OpenAIProvider, "ollama": OllamaProvider}


def provider_kind(name: str, cfg: dict) -> str:
    return str(cfg.get("kind", name))


def needs_key(name: str, cfg: dict) -> bool:
    kind = provider_kind(name, cfg)
    if kind == "anthropic":
        return True
    if kind == "openai":
        base = str(cfg.get("base_url", ""))
        return "api.openai.com" in base or "openrouter.ai" in base or bool(cfg.get("api_key_env"))
    return False


def has_key(cfg: dict) -> bool:
    return bool(cfg.get("api_key") or os.environ.get(str(cfg.get("api_key_env", "")), ""))


def make_provider(name: str, cfg: dict) -> Provider:
    # A custom provider section may set kind = "openai" to reuse a back-end under its own name.
    kind = provider_kind(name, cfg)
    if kind not in _KINDS:
        raise ProviderError(f"Unknown provider '{name}'. Use one of: {', '.join(_KINDS)}")
    provider = _KINDS[kind](cfg)
    provider.name = name
    return provider
