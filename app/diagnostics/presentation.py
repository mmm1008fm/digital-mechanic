from app.diagnostics.models import Answer, DiagnosticResult, SessionState, SessionView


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
    degraded = state in ("normal", "anomaly") and result.audio_quality.reason_code is not None
    return SessionView(
        diagnostic=result,
        state=state,
        message=f"{MESSAGES[state]} {QUALITY_WARNING}" if degraded else MESSAGES[state],
        assessment=assessment if state == "anomaly" else None,
        can_preview=state == "anomaly",
    )
