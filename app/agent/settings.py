"""Подключение LLM для диалога агента.

Поставщик выбирается переменной `DIGITAL_MECHANIC_LLM_PROVIDER`:

- `anthropic` — Claude через официальный SDK `anthropic`. Ключ не обязателен: без
  `ANTHROPIC_API_KEY` SDK берёт вход из профиля `ant auth login` (`~/.config/anthropic`)
  и сам обновляет токен. Модель по умолчанию `claude-sonnet-5-5`;
- `openai` — любой OpenAI-совместимый адрес: локальная модель (`http://127.0.0.1:11434/v1`
  у Ollama, vLLM) или шлюз. Нужны `DIGITAL_MECHANIC_LLM_BASE_URL`, `DIGITAL_MECHANIC_LLM_API_KEY`
  (для локальной модели подойдёт любое значение) и `DIGITAL_MECHANIC_LLM_MODEL`.
  Если поставщик не указан, но заданы адрес, ключ и модель, выбирается `openai`.

Общие переменные:

- `DIGITAL_MECHANIC_LLM_MODEL` — имя модели. Модель должна уметь вызывать инструменты;
- `DIGITAL_MECHANIC_LLM_TIMEOUT` — предел на весь ответ агента в секундах, по умолчанию 30.

Без настроенного поставщика чат работает по запасному пути без LLM: дословные выдержки
из руководств. Тот же путь включается при любом сбое модели.
"""

import os
from collections.abc import Mapping

from pydantic_ai.models import Model

DEFAULT_TIMEOUT = 30.0
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"


def provider_from_env(env: Mapping[str, str] = os.environ) -> str | None:
    provider = env.get("DIGITAL_MECHANIC_LLM_PROVIDER", "").strip().lower()
    if provider in {"anthropic", "openai"}:
        return provider
    if provider:
        return None
    if all(env.get(f"DIGITAL_MECHANIC_LLM_{key}", "").strip() for key in ("BASE_URL", "API_KEY", "MODEL")):
        return "openai"
    return None


def llm_from_env(env: Mapping[str, str] = os.environ) -> Model | None:
    provider = provider_from_env(env)
    name = env.get("DIGITAL_MECHANIC_LLM_MODEL", "").strip()
    if provider == "anthropic":
        from anthropic import AsyncAnthropic
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider

        # Клиент без аргументов: ключ из ANTHROPIC_API_KEY или вход `ant auth login`.
        client = AsyncAnthropic(max_retries=1)
        return AnthropicModel(name or DEFAULT_ANTHROPIC_MODEL, provider=AnthropicProvider(anthropic_client=client))
    if provider == "openai":
        base_url, api_key = (env.get(f"DIGITAL_MECHANIC_LLM_{key}", "").strip() for key in ("BASE_URL", "API_KEY"))
        if not (base_url and api_key and name):
            return None
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider

        return OpenAIChatModel(name, provider=OpenAIProvider(base_url=base_url, api_key=api_key))
    return None


def timeout_from_env(env: Mapping[str, str] = os.environ) -> float:
    try:
        timeout = float(env.get("DIGITAL_MECHANIC_LLM_TIMEOUT", ""))
    except ValueError:
        return DEFAULT_TIMEOUT
    return timeout if timeout > 0 else DEFAULT_TIMEOUT
