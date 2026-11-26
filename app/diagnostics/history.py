import time
from collections.abc import Callable
from datetime import datetime
from itertools import takewhile
from typing import Literal

from pydantic import BaseModel, ValidationError

from app.diagnostics.adapter import (
    DiagnosticAdapter,
    DiagnosticNotFound,
    InvalidDiagnosticResult,
)
from app.diagnostics.models import (
    AudioQuality,
    DiagnosticResult,
    DiagnosticStatus,
    NonBlank,
    SessionState,
    SessionSummary,
    VehicleSummary,
)
from app.diagnostics.presentation import present_result

# Названия условных кодов Mock API из раздела 5 ТЗ. Для кода вне таблицы названия нет.
FAULT_TITLES = {
    "F01": "Клапанный механизм",
    "F02": "Низкое давление масла",
    "F03": "Перегрев, охлаждающая жидкость в масле",
    "F04": "Ремённый привод агрегатов",
    "F05": "Генератор",
    "F06": "Сцепление",
    "F07": "Коробка передач",
    "F08": "Дизельная топливоподача",
    "F09": "Турбокомпрессор, наддув",
    "F10": "Компрессор пневмотормозов, насос ГУР",
    "F11": "Рециркуляция отработавших газов",
    "F12": "Зажигание",
    "F13": "Подача бензина",
    "F14": "Цепь ГРМ, гидронатяжитель",
}
# Срок жизни кэша проверок машины, секунды. Сводка по парку иначе повторяет все запросы к ML.
CACHE_TTL = 60.0
# Изменение anomaly_score между пригодными проверками, меньше которого тенденция считается ровной.
SCORE_STEP = 0.05
UNUSABLE = ("retry_recording", "review_recording")

Trend = Literal["rising", "falling", "stable"]
CheckError = Literal["not_found", "invalid_ml_result"]
CHECK_ERRORS: dict[CheckError, str] = {
    "not_found": "сервис диагностики не знает эту проверку",
    "invalid_ml_result": "сервис диагностики вернул неверный результат",
}


class CheckView(BaseModel):
    """Проверка в истории машины. У непригодной записи код, оценка и уверенность равны `null`."""

    session_id: NonBlank
    label: NonBlank
    checked_at: datetime | None
    # `null`, если результат проверки не получен. Причина тогда в `error`.
    state: SessionState | None = None
    status: DiagnosticStatus | None = None
    anomaly_code: NonBlank | None = None
    anomaly_title: NonBlank | None = None
    anomaly_score: float | None = None
    confidence: float | None = None
    audio_quality: AudioQuality | None = None
    error: CheckError | None = None


class PastRequest(BaseModel):
    """Заявка на дефектовку в памяти по машине."""

    request_id: NonBlank
    session_id: NonBlank
    confirmed_at: datetime | None = None
    summary: NonBlank


# Поставщик заявок машины по `vehicle_id`. Подключается, когда появится хранилище заявок.
RequestSource = Callable[[str], list[PastRequest]]


class Memory(BaseModel):
    """Сводка истории для агента. Тенденция считается только по пригодным проверкам."""

    # Код последнего пригодного отклонения, если он уже был на более ранней проверке.
    repeated_code: NonBlank | None
    # Сколько последних пригодных проверок подряд показали отклонение.
    anomaly_streak: int
    # Последняя оценка к предыдущей. `null`, если оценок меньше двух.
    score_trend: Trend | None
    score_change: float | None
    # Сколько последних записей подряд непригодны.
    failed_recordings_in_a_row: int
    requests_total: int
    summary: str


class VehicleHistory(BaseModel):
    vehicle: VehicleSummary
    # От ранней проверки к поздней, как их отдаёт адаптер.
    checks: list[CheckView]
    memory: Memory
    requests: list[PastRequest]


def decimal(value: float) -> str:
    return f"{value:.2f}".replace(".", ",")


def fault_name(check: CheckView) -> str:
    return f"{check.anomaly_code} «{check.anomaly_title}»" if check.anomaly_title else str(check.anomaly_code)


def load_check(adapter: DiagnosticAdapter, vehicle_id: str, session: SessionSummary) -> CheckView:
    """Недоступность ML уходит наверх. Остальные сбои остаются пометкой у одной проверки."""
    check = CheckView(session_id=session.session_id, label=session.label, checked_at=session.checked_at)
    try:
        result = DiagnosticResult.model_validate(adapter.get_result(vehicle_id, session.session_id))
        if (result.vehicle_id, result.session_id) != (vehicle_id, session.session_id):
            raise InvalidDiagnosticResult
    except DiagnosticNotFound:
        return check.model_copy(update={"error": "not_found"})
    except (InvalidDiagnosticResult, ValidationError):
        return check.model_copy(update={"error": "invalid_ml_result"})
    view = present_result(result)
    shown = view.diagnostic
    return check.model_copy(
        update={
            "state": view.state,
            "status": shown.status,
            "anomaly_code": shown.anomaly_code,
            "anomaly_title": FAULT_TITLES.get(shown.anomaly_code or ""),
            "anomaly_score": shown.anomaly_score,
            "confidence": shown.confidence,
            "audio_quality": shown.audio_quality,
        }
    )


class CheckHistory:
    """Проверки машин из адаптера с коротким кэшем по машине."""

    def __init__(
        self, adapter: DiagnosticAdapter, ttl: float = CACHE_TTL, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._adapter = adapter
        self._ttl = ttl
        self._clock = clock
        self._cache: dict[str, tuple[float, list[CheckView]]] = {}

    def vehicles(self) -> list[VehicleSummary]:
        return self._adapter.list_vehicles()

    def checks(self, vehicle_id: str) -> list[CheckView]:
        cached = self._cache.get(vehicle_id)
        if cached and cached[0] > self._clock():
            return cached[1]
        checks = [load_check(self._adapter, vehicle_id, session) for session in self._adapter.list_sessions(vehicle_id)]
        self._cache[vehicle_id] = (self._clock() + self._ttl, checks)
        return checks


def summarize(checks: list[CheckView], requests: list[PastRequest] | None = None) -> Memory:
    usable = [check for check in checks if check.state in ("normal", "anomaly")]
    streak = sum(1 for _ in takewhile(lambda check: check.state == "anomaly", reversed(usable)))
    code = usable[-1].anomaly_code if streak else None
    repeated = code if code and any(check.anomaly_code == code for check in usable[:-1]) else None
    scores = [check.anomaly_score for check in usable if check.anomaly_score is not None]
    change = round(scores[-1] - scores[-2], 2) if len(scores) > 1 else None
    trend: Trend | None = None
    if change is not None:
        trend = "rising" if change >= SCORE_STEP else "falling" if change <= -SCORE_STEP else "stable"
    failed = sum(1 for _ in takewhile(lambda check: check.state in UNUSABLE, reversed(checks)))

    lines = [f"Проверок: {len(checks)}, пригодных: {len(usable)}."]
    if failed:
        lines.append(f"Непригодных записей подряд в конце истории: {failed}. По ним вывод о двигателе не делается.")
    if usable:
        last = usable[-1]
        when = f" ({last.checked_at:%d.%m.%Y})" if last.checked_at else ""
        if streak:
            lines.append(f"Последняя пригодная проверка{when}: отклонение {fault_name(last)}.")
            lines.append(
                "Этот код уже был на более ранней проверке." if repeated else "Раньше этот код у машины не встречался."
            )
            if streak > 1:
                lines.append(f"Отклонение держится на {streak} пригодных проверках подряд.")
        else:
            lines.append(f"Последняя пригодная проверка{when}: без отклонений.")
    if trend:
        word = {"rising": "растёт", "falling": "снижается", "stable": "без заметных изменений"}[trend]
        lines.append(f"anomaly_score по пригодным проверкам {word}: {decimal(scores[-2])} → {decimal(scores[-1])}.")
    if requests is not None:
        lines.append(f"Заявок по машине: {len(requests)}.")
    return Memory(
        repeated_code=repeated,
        anomaly_streak=streak,
        score_trend=trend,
        score_change=change,
        failed_recordings_in_a_row=failed,
        requests_total=len(requests or []),
        summary=" ".join(lines),
    )


def vehicle_history(history: CheckHistory, vehicle_id: str, requests: RequestSource | None = None) -> VehicleHistory:
    """История проверок и заявок машины для интерфейса и для инструмента агента."""
    vehicle = next((item for item in history.vehicles() if item.vehicle_id == vehicle_id), None)
    if vehicle is None:
        raise DiagnosticNotFound
    checks = history.checks(vehicle_id)
    past = requests(vehicle_id) if requests else None
    return VehicleHistory(vehicle=vehicle, checks=checks, memory=summarize(checks, past), requests=past or [])
