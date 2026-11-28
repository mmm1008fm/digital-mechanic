"""Выбор поставщика LLM из окружения: Claude через вход `ant`, OpenAI-совместимый адрес или без модели."""

import pytest
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.openai import OpenAIChatModel

from app.agent.settings import (
    DEFAULT_ANTHROPIC_MODEL,
    llm_from_env,
    provider_from_env,
    timeout_from_env,
)

OPENAI = {
    "DIGITAL_MECHANIC_LLM_BASE_URL": "http://127.0.0.1:11434/v1",
    "DIGITAL_MECHANIC_LLM_API_KEY": "local",
    "DIGITAL_MECHANIC_LLM_MODEL": "qwen2.5:1.5b-instruct",
}


def test_without_settings_there_is_no_model():
    assert llm_from_env({}) is None
    assert provider_from_env({}) is None


def test_anthropic_needs_no_key_and_defaults_to_sonnet(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    model = llm_from_env({"DIGITAL_MECHANIC_LLM_PROVIDER": "anthropic"})
    assert isinstance(model, AnthropicModel) and model.model_name == DEFAULT_ANTHROPIC_MODEL == "claude-sonnet-5-5"
    named = llm_from_env({"DIGITAL_MECHANIC_LLM_PROVIDER": "Anthropic", "DIGITAL_MECHANIC_LLM_MODEL": "claude-haiku-5-5"})
    assert named.model_name == "claude-haiku-5-5"


def test_openai_compatible_address_for_local_model():
    assert provider_from_env(OPENAI) == "openai"
    model = llm_from_env(OPENAI)
    assert isinstance(model, OpenAIChatModel) and model.model_name == "qwen2.5:1.5b-instruct"
    assert llm_from_env({**OPENAI, "DIGITAL_MECHANIC_LLM_PROVIDER": "openai"}).model_name == "qwen2.5:1.5b-instruct"


@pytest.mark.parametrize("missing", ["DIGITAL_MECHANIC_LLM_BASE_URL", "DIGITAL_MECHANIC_LLM_API_KEY", "DIGITAL_MECHANIC_LLM_MODEL"])
def test_openai_without_one_setting_falls_back(missing):
    settings = {key: value for key, value in OPENAI.items() if key != missing}
    assert llm_from_env({**settings, "DIGITAL_MECHANIC_LLM_PROVIDER": "openai"}) is None


def test_unknown_provider_falls_back_even_with_openai_settings():
    assert llm_from_env({**OPENAI, "DIGITAL_MECHANIC_LLM_PROVIDER": "yandex"}) is None


@pytest.mark.parametrize(("value", "expected"), [("", 30.0), ("12", 12.0), ("-3", 30.0), ("abc", 30.0)])
def test_timeout(value, expected):
    assert timeout_from_env({"DIGITAL_MECHANIC_LLM_TIMEOUT": value}) == expected
