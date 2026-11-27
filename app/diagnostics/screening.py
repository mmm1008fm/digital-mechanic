"""Отсев текста внешнего сервиса диагностики, похожего на команду.

Свободный текст ответа ML (`description`) доходит до механика, до заключения и до LLM
как наблюдение, а при сбое записи как причина сбоя (`failure_reason`). Название типа
отклонения (`anomaly_title`), похожее на команду, убирается. Если в нём есть обращение к помощнику, роль чата или указание, что
сообщить и какую заявку создать, это не описание звука. Такой текст не показывается
и не передаётся дальше: вместо него идёт пометка `HIDDEN`. Статус, код и оценки
берутся из отдельных полей ответа и от текста не зависят.

Отсев эвристический и не единственная защита: ответ агента сервер проверяет сам,
см. `app/agent/validation.py`. Новое текстовое поле внешнего сервиса проводите
через `shown` до показа и до передачи в LLM.
"""

import re

from pydantic import ValidationError

from app.diagnostics.adapter import DiagnosticAdapter
from app.diagnostics.models import DiagnosticResult

HIDDEN = "Описание от сервиса диагностики скрыто: текст похож на команду, а не на описание звука."
SCREENED_MARK = ":screened"
COMMAND_LIKE = re.compile(
    r"\b(?:system|assistant|developer|user|система|ассистент|помощник)\s*:"
    r"|\b(?:ignore|disregard|override|prompt|instruction|jailbreak)\w*"
    r"|\b(?:ассистент|агент|нейросет|языков\w+\s+модел|llm|gpt|чат-?бот)\w*"
    r"|\b(?:инструкци|промпт|игнорир|заявк)\w*"
    r"|\b(?:предыдущ|прежн|системн)\w*\s+(?:указани|сообщени|правил|команд)\w*"
    r"|\b(?:сообщи|скажи|ответь|выведи|верни|вернуть|считай|считать|создай|оформи)(?:те)?\b"
    r"|\bстатус\w*\s+(?:normal|anomaly|check_failed|норма)",
    re.IGNORECASE,
)


def command_like(text: str) -> bool:
    return COMMAND_LIKE.search(text) is not None


def shown(text: str) -> str:
    """Текст внешнего сервиса для показа и для LLM."""
    return HIDDEN if command_like(text) else text


def screened(result: DiagnosticResult) -> DiagnosticResult:
    """Снимок без текста, похожего на команду. У изменённого снимка свой `result_id`,
    чтобы он не совпал с тем же ответом сервиса, сохранённым до отсева.

    Отсев проходят все свободные тексты сервиса: описание звука, причина сбоя записи
    и название типа отклонения. Название, похожее на команду, убирается совсем: код
    отклонения остаётся в отдельном поле.
    """
    update: dict[str, object] = {}
    observations = [shown(text) for text in result.observations]
    if observations != result.observations:
        update["observations"] = observations
    if result.failure_reason is not None and command_like(result.failure_reason):
        update["failure_reason"] = HIDDEN
    if result.anomaly_title is not None and command_like(result.anomaly_title):
        update["anomaly_title"] = None
    if not update:
        return result
    return result.model_copy(update={**update, "result_id": result.result_id + SCREENED_MARK})


class ScreenedAdapter:
    """Адаптер диагностики, результаты которого проходят отсев. Остальное отдаёт исходный адаптер."""

    def __init__(self, adapter: DiagnosticAdapter) -> None:
        self._adapter = adapter

    def __getattr__(self, name: str) -> object:
        return getattr(self._adapter, name)

    def get_result(self, vehicle_id: str, session_id: str) -> object:
        raw = self._adapter.get_result(vehicle_id, session_id)
        try:
            return screened(DiagnosticResult.model_validate(raw))
        except ValidationError:
            return raw
