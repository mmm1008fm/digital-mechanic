from app.diagnostics.models import Answer, DiagnosticResult, SessionState, SessionView


MESSAGES = {
    "normal": "В этой записи модель не выявила значимых отклонений.",
    "anomaly": "Модель обнаружила акустическое отклонение. Причину нужно проверить.",
    "retry_recording": "Проверка не дала пригодного результата. Повторите запись.",
    "review_recording": "Уточните качество записи или запишите двигатель повторно.",
}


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
            update={"observations": [], "anomaly_code": None, "anomaly_score": None, "confidence": None}
        )
    return SessionView(
        diagnostic=result,
        state=state,
        message=MESSAGES[state],
        assessment=assessment if state == "anomaly" else None,
        can_preview=state == "anomaly",
    )
