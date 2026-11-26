"""Подключение LLM через OpenAI-совместимый API.

Переменные окружения:

- `DIGITAL_MECHANIC_LLM_BASE_URL` — адрес API, например `https://openrouter.ai/api/v1`,
  совместимый шлюз YandexGPT или GigaChat, локальный `http://127.0.0.1:11434/v1`;
- `DIGITAL_MECHANIC_LLM_API_KEY` — ключ. Для локальной модели без ключа подойдёт любое значение;
- `DIGITAL_MECHANIC_LLM_MODEL` — имя модели у провайдера. Модель должна уметь вызывать инструменты;
- `DIGITAL_MECHANIC_LLM_TIMEOUT` — предел на весь ответ агента в секундах, по умолчанию 30;
- `DIGITAL_MECHANIC_KNOWLEDGE_DB` — база руководств, по умолчанию `data/knowledge.sqlite3`.

Без адреса, ключа или имени модели чат работает по запасному пути без LLM.
"""

import os
from collections.abc import Mapping
from pathlib import Path

from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

from app.knowledge.registry import KnowledgeStore

DEFAULT_TIMEOUT = 30.0
DEFAULT_KNOWLEDGE_DB = "data/knowledge.sqlite3"


def llm_from_env(env: Mapping[str, str] = os.environ) -> Model | None:
    base_url, api_key, name = (
        env.get(f"DIGITAL_MECHANIC_LLM_{key}", "").strip() for key in ("BASE_URL", "API_KEY", "MODEL")
    )
    if not (base_url and api_key and name):
        return None
    return OpenAIChatModel(name, provider=OpenAIProvider(base_url=base_url, api_key=api_key))


def timeout_from_env(env: Mapping[str, str] = os.environ) -> float:
    try:
        timeout = float(env.get("DIGITAL_MECHANIC_LLM_TIMEOUT", ""))
    except ValueError:
        return DEFAULT_TIMEOUT
    return timeout if timeout > 0 else DEFAULT_TIMEOUT


def knowledge_from_env(env: Mapping[str, str] = os.environ) -> KnowledgeStore | None:
    path = Path(env.get("DIGITAL_MECHANIC_KNOWLEDGE_DB", DEFAULT_KNOWLEDGE_DB))
    return KnowledgeStore(path) if path.is_file() else None
