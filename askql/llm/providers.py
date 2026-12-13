from __future__ import annotations

import os
import uuid

from ..errors import LLMError
from .base import BaseLLM, Prompt, post_json


def _env(name: str, default: str = "") -> str:
    """ASKQL_* wins; ASK2DB_* and NL2Q_* still honoured (pre-rename deployments)."""
    if name in os.environ:
        return os.environ[name]
    if name.startswith("ASKQL_"):
        suffix = name[len("ASKQL_"):]
        if "ASK2DB_" + suffix in os.environ:
            return os.environ["ASK2DB_" + suffix]
        return os.environ.get("NL2Q_" + suffix, default)
    return default


class AnthropicLLM(BaseLLM):
    name = "anthropic"

    def __init__(self, api_key: str, model: str | None = None):
        self.api_key = api_key
        self.model = model or _env("ASKQL_MODEL", "claude-sonnet-5-5")

    def generate(self, prompt: Prompt) -> str:
        data = post_json(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
            {
                "model": self.model,
                "max_tokens": 1024,
                "system": prompt.system,
                "messages": prompt.messages,
            },
        )
        try:
            return "".join(b.get("text", "") for b in data["content"])
        except (KeyError, TypeError) as e:
            raise LLMError(f"Unexpected Anthropic response: {str(data)[:200]}") from e


class OpenAICompatLLM(BaseLLM):
    """OpenAI, Azure-compatible gateways, Ollama, vLLM, LM Studio, Groq, ..."""

    name = "openai"

    def __init__(self, api_key: str = "", model: str | None = None, base_url: str | None = None):
        self.api_key = api_key
        self.model = model or _env("ASKQL_MODEL", "gpt-4o-mini")
        self.base_url = (base_url or os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")

    def generate(self, prompt: Prompt) -> str:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        data = post_json(
            f"{self.base_url}/chat/completions",
            headers,
            {
                "model": self.model,
                "temperature": 0,
                "messages": [{"role": "system", "content": prompt.system}, *prompt.messages],
            },
        )
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"Unexpected response: {str(data)[:200]}") from e


# OpenCode Zen (now "OpenCode Console"): one API key, every major model,
# served through OpenAI-compatible inference endpoints that Console
# translates to each model's native API. Docs: https://opencode.ai/docs/zen/
ZEN_BASE_URL = "https://opencode.ai/inference/openai/v1"
ZEN_DEFAULT_MODEL = "claude-sonnet-5-5"


def _zen_key() -> str:
    """Console API key: ASKQL_OPENCODE_API_KEY, else OPENCODE_API_KEY / OPENCODE_ZEN_API_KEY."""
    return (_env("ASKQL_OPENCODE_API_KEY", "")
            or os.getenv("OPENCODE_API_KEY", "")
            or os.getenv("OPENCODE_ZEN_API_KEY", ""))


class OpenCodeZenLLM(OpenAICompatLLM):
    """OpenCode Zen/Console via its OpenAI-compatible Chat Completions endpoint.

    A stable per-instance session id is sent as ``x-opencode-session`` so
    Console can route consistently and reuse its prompt cache (required
    for Go-plan keys). Any text model id from
    https://opencode.ai/inference/v1/models (e.g. claude-sonnet-5-5,
    deepseek-v4.1-flash, gpt-5.5) can be selected with ASKQL_MODEL.
    """

    name = "opencode-zen"

    def __init__(self, api_key: str | None = None, model: str | None = None,
                 base_url: str | None = None):
        key = api_key or _zen_key()
        if not key:
            raise LLMError(
                "OPENCODE_API_KEY is not set. Create a Console API key at "
                "https://opencode.ai/console (Account → Personal API keys) "
                "and set OPENCODE_API_KEY or ASKQL_OPENCODE_API_KEY.")
        base = (base_url or os.getenv("OPENCODE_BASE_URL", "")
                or _env("ASKQL_ZEN_BASE_URL", "") or ZEN_BASE_URL).rstrip("/")
        super().__init__(key, model or _env("ASKQL_MODEL", ZEN_DEFAULT_MODEL), base)
        self.session_id = "ses_" + uuid.uuid4().hex[:24]

    def generate(self, prompt: Prompt) -> str:
        data = post_json(
            f"{self.base_url}/chat/completions",
            {"Authorization": f"Bearer {self.api_key}",
             "x-opencode-session": self.session_id},
            {
                "model": self.model,
                "temperature": 0,
                "messages": [{"role": "system", "content": prompt.system}, *prompt.messages],
            },
        )
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as e:
            raise LLMError(f"Unexpected OpenCode Zen response: {str(data)[:200]}") from e


def get_llm(provider: str | None = None) -> BaseLLM:
    """Choose a provider from ASKQL_LLM_PROVIDER, else from available API keys,
    else fall back to the offline rule-based translator."""
    provider = (provider or _env("ASKQL_LLM_PROVIDER", "")).lower()
    if not provider:
        if os.getenv("ANTHROPIC_API_KEY"):
            provider = "anthropic"
        elif os.getenv("OPENAI_API_KEY"):
            provider = "openai"
        elif _zen_key():
            provider = "opencode-zen"
        else:
            provider = "offline"

    if provider == "anthropic":
        key = os.getenv("ANTHROPIC_API_KEY")
        if not key:
            raise LLMError("ANTHROPIC_API_KEY is not set.")
        return AnthropicLLM(key)
    if provider == "openai":
        key = os.getenv("OPENAI_API_KEY")
        if not key:
            raise LLMError("OPENAI_API_KEY is not set.")
        return OpenAICompatLLM(key)
    if provider == "ollama":
        return OpenAICompatLLM(
            "", _env("ASKQL_MODEL", "llama3.1"),
            os.getenv("OPENAI_BASE_URL", "http://localhost:11434/v1"),
        )
    if provider in {"opencode-zen", "zen", "opencode", "console"}:
        return OpenCodeZenLLM()
    if provider == "offline":
        from .offline import OfflineLLM

        return OfflineLLM()
    raise LLMError(f"Unknown provider {provider!r} "
                   "(anthropic | openai | ollama | opencode-zen | offline)")
