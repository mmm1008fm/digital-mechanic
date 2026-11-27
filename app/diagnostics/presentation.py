"""Что видит механик по результату проверки: состояние, сообщение и вердикт по отклонению.

Вердикт собирается без языковой модели. Риск и рекомендация берутся из утверждений заключения
со ссылкой на страницу руководства. Где таких утверждений нет, вердикт прямо говорит, что в
руководствах на двигатель сведений не найдено, а рекомендация ограничена результатом диагностики
и помечена как данные диагностики, а не руководства.
"""

from app.diagnostics.assessment import without_content
from app.diagnostics.models import (
    Answer,
    Claim,
    DiagnosticResult,
    SessionState,
    SessionView,
    Verdict,
    VerdictPart,
)


MESSAGES = {
    "normal": "В этой записи модель не выявила значимых отклонений. Эксплуатацию можно продолжать.",
    "anomaly": "Модель обнаружила акустическое отклонение. Причину нужно проверить.",
    "retry_recording": "Проверка не дала пригодного результата. Повторите запись.",
    "review_recording": "Уточните качество записи или запишите двигатель повторно.",
}
QUALITY_WARNING = (
    "Запись с помехами, поэтому уверенность модели снижена. "
    "Если результат вызывает сомнения, запишите двигатель повторно."
)


def session_state(result: DiagnosticResult) -> SessionState:
    if result.status == "check_failed" or result.audio_quality.status == "fail":
        return "retry_recording"
    if result.audio_quality.status == "unknown":
        return "review_recording"
    return result.status


QUOTE_IN_MESSAGE = 240
MORE_BELOW = "Полные выдержки со страницами — ниже."


def state_message(result: DiagnosticResult) -> str:
    """Сообщение о состоянии записи без вердикта: его же чат отдаёт как наблюдение диагностики."""
    state = session_state(result)
    degraded = state in ("normal", "anomaly") and result.audio_quality.reason_code is not None
    return f"{MESSAGES[state]} {QUALITY_WARNING}" if degraded else MESSAGES[state]


def number(value: float) -> str:
    return f"{value:.2f}".replace(".", ",")


def manual_parts(assessment: Answer | None, kinds: tuple[str, ...]) -> list[VerdictPart]:
    """Утверждения заключения нужных типов со страницей руководства; первый тип, по которому они есть."""
    if assessment is None:
        return []
    citations = {citation.citation_id: citation for citation in assessment.citations}
    for kind in kinds:
        found: list[Claim] = [
            claim
            for claim in assessment.claims
            if claim.kind == kind and claim.citation_ids and not without_content(claim.text)
        ]
        if found:
            return [
                VerdictPart(
                    source="manual",
                    text=claim.text,
                    citations=[citations[key] for key in dict.fromkeys(claim.citation_ids)],
                )
                for claim in found
            ]
    return []


def diagnostic_recommendation(result: DiagnosticResult) -> str:
    """Только то, что прямо следует из результата диагностики: тип, оценки и необходимость проверить причину."""
    name = result.anomaly_code or "без кода"
    if result.anomaly_code and result.anomaly_title:
        name = f"{result.anomaly_code} «{result.anomaly_title}»"
    scores = [
        f"{label} {number(value)}"
        for label, value in (("оценка отклонения", result.anomaly_score), ("уверенность модели", result.confidence))
        if value is not None
    ]
    return (
        f"По данным диагностики, а не руководства: сервис отнёс запись к типу {name}"
        + (f" ({', '.join(scores)})" if scores else "")
        + ". Это кандидат на неисправность: передайте машину на ручную дефектовку, для этого оформите заявку."
    )


def build_verdict(result: DiagnosticResult, assessment: Answer | None) -> Verdict:
    model = result.engine_model
    risk = manual_parts(assessment, ("risk",)) or [
        VerdictPart(
            source="none",
            text=f"В руководствах на двигатель {model} сведений о риске по этому отклонению не найдено.",
        )
    ]
    recommendation = manual_parts(assessment, ("check", "repair")) or [
        VerdictPart(
            source="none",
            text=f"В руководствах на двигатель {model} порядка проверки по этому отклонению не найдено.",
        ),
        VerdictPart(source="diagnostic", text=diagnostic_recommendation(result)),
    ]
    return Verdict(
        anomaly_code=result.anomaly_code,
        anomaly_title=result.anomaly_title,
        anomaly_score=result.anomaly_score,
        confidence=result.confidence,
        risk=risk,
        recommendation=recommendation,
    )


def clipped(text: str) -> str:
    text = " ".join(text.split())
    if len(text) <= QUOTE_IN_MESSAGE:
        return text
    return text[:QUOTE_IN_MESSAGE].rsplit(None, 1)[0].rstrip(".,;:") + " …"


def line(label: str, parts: list[VerdictPart]) -> str:
    """Строка сообщения: первая выдержка руководства с документом и страницей либо честные строки без источника."""
    first = parts[0]
    if first.source != "manual":
        opening = f"{label}: {first.text[0].lower()}{first.text[1:]}"
        return " ".join([opening, *(part.text for part in parts[1:])])
    source = first.citations[0]
    more = f" Ещё выдержек: {len(parts) - 1}." if len(parts) > 1 else ""
    return f"{label} по руководству {source.document_id}, стр. {source.pdf_page}: «{clipped(first.text)}».{more}"


def verdict_message(verdict: Verdict) -> str:
    text = f"{line('Риск', verdict.risk)} {line('Рекомендация', verdict.recommendation)}"
    manual = any(part.source == "manual" for part in (*verdict.risk, *verdict.recommendation))
    return f"{text} {MORE_BELOW}" if manual else text


def present_result(result: DiagnosticResult, assessment: Answer | None = None) -> SessionView:
    """`assessment` передаётся только для пригодного отклонения."""
    state = session_state(result)

    if state in ("retry_recording", "review_recording"):
        result = result.model_copy(
            update={
                "observations": [],
                "anomaly_code": None,
                "anomaly_title": None,
                "anomaly_score": None,
                "confidence": None,
            }
        )
    message = state_message(result)
    verdict = build_verdict(result, assessment) if state == "anomaly" else None
    if verdict is not None:
        message = f"{message} {verdict_message(verdict)}"
    return SessionView(
        diagnostic=result,
        state=state,
        message=message,
        assessment=assessment if state == "anomaly" else None,
        can_preview=state == "anomaly",
        verdict=verdict,
    )
