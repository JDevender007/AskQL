"""OpenCode Zen (Console) provider: selection, env handling, request shape."""
import pytest

import askql.llm.providers as providers
from askql.errors import LLMError
from askql.llm.base import Prompt
from askql.llm.providers import ZEN_BASE_URL, OpenCodeZenLLM, get_llm

_ENV_NAMES = [
    "ASKQL_LLM_PROVIDER", "ASK2DB_LLM_PROVIDER", "NL2Q_LLM_PROVIDER",
    "ASKQL_MODEL", "ASK2DB_MODEL", "NL2Q_MODEL",
    "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENCODE_API_KEY", "OPENCODE_ZEN_API_KEY",
    "ASKQL_OPENCODE_API_KEY", "ASK2DB_OPENCODE_API_KEY", "NL2Q_OPENCODE_API_KEY",
    "OPENAI_BASE_URL", "OPENCODE_BASE_URL", "ASKQL_ZEN_BASE_URL",
]


@pytest.fixture()
def clean_env(monkeypatch):
    for name in _ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_zen_aliases_and_defaults(clean_env):
    clean_env.setenv("OPENCODE_API_KEY", "oc_sk_test")
    for alias in ("opencode-zen", "zen", "opencode", "console"):
        llm = get_llm(alias)
        assert isinstance(llm, OpenCodeZenLLM)
        assert llm.name == "opencode-zen"
        assert llm.base_url == ZEN_BASE_URL
        assert llm.model == "claude-sonnet-5-5"
        assert llm.session_id.startswith("ses_")


def test_zen_autodetected_from_key(clean_env):
    clean_env.setenv("OPENCODE_API_KEY", "oc_sk_test")
    assert isinstance(get_llm(), OpenCodeZenLLM)


def test_zen_missing_key_is_clear_error(clean_env):
    with pytest.raises(LLMError, match="OPENCODE_API_KEY is not set"):
        get_llm("opencode-zen")


def test_zen_key_precedence_and_go_base_url(clean_env):
    clean_env.setenv("OPENCODE_API_KEY", "oc_sk_generic")
    clean_env.setenv("ASKQL_OPENCODE_API_KEY", "oc_sk_askql")
    clean_env.setenv("OPENCODE_BASE_URL", "https://opencode.ai/inference/go/openai/v1")
    llm = OpenCodeZenLLM()
    assert llm.api_key == "oc_sk_askql"  # ASKQL_ wins over the generic name
    assert llm.base_url == "https://opencode.ai/inference/go/openai/v1"


def test_zen_generate_request_shape(monkeypatch, clean_env):
    clean_env.setenv("OPENCODE_API_KEY", "oc_sk_test")
    captured = {}

    def fake_post_json(url, headers, payload, timeout=60):
        captured.update(url=url, headers=headers, payload=payload)
        return {"choices": [{"message": {"content": "```sql\nSELECT 1\n```"}}]}

    monkeypatch.setattr(providers, "post_json", fake_post_json)
    llm = OpenCodeZenLLM(model="deepseek-v4.1-flash")
    out = llm.generate(Prompt("sys", [{"role": "user", "content": "q"}]))
    assert "SELECT 1" in out
    assert captured["url"] == "https://opencode.ai/inference/openai/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer oc_sk_test"
    assert captured["headers"]["x-opencode-session"] == llm.session_id
    assert captured["payload"]["model"] == "deepseek-v4.1-flash"
    assert captured["payload"]["temperature"] == 0
    assert captured["payload"]["messages"][0] == {"role": "system", "content": "sys"}


def test_zen_model_from_env(clean_env):
    clean_env.setenv("OPENCODE_API_KEY", "oc_sk_test")
    clean_env.setenv("ASKQL_MODEL", "gpt-5.5")
    assert OpenCodeZenLLM().model == "gpt-5.5"
