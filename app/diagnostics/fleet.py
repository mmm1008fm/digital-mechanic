from collections.abc import Callable
from typing import Literal, NamedTuple

from pydantic import BaseModel

from app.diagnostics.adapter import DiagnosticNotFound, InvalidDiagnosticResult
from app.diagnostics.history import (
    CHECK_ERRORS,
    SCORE_STEP,
    UNUSABLE,
    CheckHistory,
    CheckView,
    Memory,
    Trend,
    decimal,
    fault_name,
    summarize,
)
from app.diagnostics.models import VehicleSummary

# Отклонение с такой оценкой уходит в карантин сразу, без истории.
QUARANTINE_SCORE = 0.85
# Столько пригодных проверок подряд с отклонением и ростом оценки тоже дают карантин.
GROWTH_STREAK = 2

Group = Literal["quarantine", "attention", "no_data", "ready"]
# Порядок групп задаёт порядок приоритетного списка.
GROUPS: dict[Group, str] = {
    "quarantine": "Карантин",
    "attention": "Требует внимания",
    "no_data": "Нет данных",
    "ready": "Готово к работе",
}


class Rule(NamedTuple):
    code: str
    group: Group
    description: str
    applies: Callable[[CheckView | None, Memory], bool]
    reason: Callable[[CheckView, Memory], str]


def is_anomaly(check: CheckView | None) -> bool:
    return check is not None and check.state == "anomaly"


def is_scored_anomaly(check: CheckView | None) -> bool:
    return is_anomaly(check) and check.anomaly_score is not None


def is_critical(check: CheckView | None, _: Memory) -> bool:
    return is_scored_anomaly(check) and check.anomaly_score >= QUARANTINE_SCORE


def is_growing(check: CheckView | None, memory: Memory) -> bool:
    return is_scored_anomaly(check) and memory.anomaly_streak >= GROWTH_STREAK and memory.score_trend == "rising"


def retry_reason(check: CheckView, memory: Memory) -> str:
    problem = (
        "качество последней записи не подтверждено"
        if check.state == "review_recording"
        else "последняя запись непригодна"
    )
    reason = f"Нужна повторная запись: {problem}, вывода о двигателе по ней нет."
    if memory.failed_recordings_in_a_row > 1:
        reason += f" Непригодных записей подряд: {memory.failed_recordings_in_a_row}."
    if memory.anomaly_streak:
        reason += " На последней пригодной проверке было отклонение: смотрите историю."
    return reason


def anomaly_reason(check: CheckView, memory: Memory) -> str:
    score = (
        "оценки отличия звука от нормы нет"
        if check.anomaly_score is None
        else f"отличие звука от нормы {decimal(check.anomaly_score)}, ниже границы карантина {decimal(QUARANTINE_SCORE)}"
    )
    repeat = "подряд не повторяется" if memory.anomaly_streak < GROWTH_STREAK else "к предыдущей проверке не вырос"
    return f"Отклонение {fault_name(check)}: {score}, {repeat}."


# Группу задаёт первое подошедшее правило. Причину дополняют остальные подошедшие правила той же группы.
RULES = (
    Rule(
        "no_checks",
        "no_data",
        "У машины нет проверок или их список не получен.",
        lambda check, _: check is None,
        lambda *_: "У машины нет доступных проверок.",
    ),
    Rule(
        "no_result",
        "no_data",
        "Результат последней проверки не получен. Вывод по более ранним проверкам не переносится.",
        lambda check, _: check is not None and check.state is None,
        lambda check, _: f"Результат проверки {check.session_id} не получен: {CHECK_ERRORS[check.error]}.",
    ),
    Rule(
        "retry_recording",
        "attention",
        "Последняя запись непригодна или её качество не подтверждено: нужна повторная запись, вывода о двигателе нет.",
        lambda check, _: check is not None and check.state in UNUSABLE,
        retry_reason,
    ),
    Rule(
        "critical_score",
        "quarantine",
        f"Отклонение на последней проверке, отличие звука от нормы не ниже {decimal(QUARANTINE_SCORE)}.",
        is_critical,
        lambda check, _: (
            f"Отклонение {fault_name(check)}: отличие звука от нормы {decimal(check.anomaly_score)}, "
            f"не ниже границы карантина {decimal(QUARANTINE_SCORE)}."
        ),
    ),
    Rule(
        "growing_anomaly",
        "quarantine",
        f"Отклонение на {GROWTH_STREAK} и более пригодных проверках подряд, отличие звука от нормы выросло "
        f"к предыдущей не меньше чем на {decimal(SCORE_STEP)}.",
        is_growing,
        lambda check, memory: (
            f"Отклонение на {memory.anomaly_streak} пригодных проверках подряд, отличие звука от нормы выросло "
            f"на {decimal(memory.score_change)} до {decimal(check.anomaly_score)}."
        ),
    ),
    Rule(
        "anomaly",
        "attention",
        "Отклонение ниже порога карантина без роста на проверках подряд: плановый контроль.",
        lambda check, _: is_anomaly(check),
        anomaly_reason,
    ),
    Rule(
        "normal",
        "ready",
        "Последняя проверка пригодна и без отклонений.",
        lambda check, _: check is not None and check.state == "normal",
        lambda *_: "Последняя проверка без отклонений.",
    ),
)


class FleetItem(BaseModel):
    vehicle: VehicleSummary
    group: Group
    rule: str
    reason: str
    # Последняя проверка машины. `null`, если проверок нет.
    latest: CheckView | None
    # Оценка последней проверки к предыдущей пригодной. `null` для непригодной записи.
    trend: Trend | None
    score_change: float | None


class GroupCount(BaseModel):
    group: Group
    title: str
    count: int


class RuleView(BaseModel):
    rule: str
    group: Group
    description: str


class FleetSummary(BaseModel):
    total: int
    groups: list[GroupCount]
    # Сначала карантин, внутри группы по убыванию anomaly_score.
    items: list[FleetItem]
    rules: list[RuleView]


def classify(vehicle: VehicleSummary, checks: list[CheckView]) -> FleetItem:
    latest = checks[-1] if checks else None
    memory = summarize(checks)
    first = next(rule for rule in RULES if rule.applies(latest, memory))
    reasons = [
        rule.reason(latest, memory) for rule in RULES if rule.group == first.group and rule.applies(latest, memory)
    ]
    scored = latest is not None and latest.anomaly_score is not None
    return FleetItem(
        vehicle=vehicle,
        group=first.group,
        rule=first.code,
        reason=" ".join(reasons),
        latest=latest,
        trend=memory.score_trend if scored else None,
        score_change=memory.score_change if scored else None,
    )


def load_checks(history: CheckHistory, vehicle_id: str) -> list[CheckView]:
    try:
        return history.checks(vehicle_id)
    except (DiagnosticNotFound, InvalidDiagnosticResult):
        return []


def risk(item: FleetItem) -> tuple[int, float]:
    score = item.latest.anomaly_score if item.latest and item.latest.anomaly_score is not None else -1.0
    return list(GROUPS).index(item.group), -score


def fleet_summary(history: CheckHistory) -> FleetSummary:
    """Сводка по последней проверке каждой машины. Недоступность ML уходит наверх целиком."""
    items = sorted(
        (classify(vehicle, load_checks(history, vehicle.vehicle_id)) for vehicle in history.vehicles()), key=risk
    )
    return FleetSummary(
        total=len(items),
        groups=[
            GroupCount(group=group, title=title, count=sum(item.group == group for item in items))
            for group, title in GROUPS.items()
        ],
        items=items,
        rules=[RuleView(rule=rule.code, group=rule.group, description=rule.description) for rule in RULES],
    )
