from app.diagnostics.models import DiagnosticResult, SessionState, SessionView


MESSAGES = {
    "normal": "В этой записи модель не выявила значимых отклонений.",
    "anomaly": "Модель обнаружила акустическое отклонение. Причину нужно проверить.",
    "retry_recording": "Проверка не дала пригодного результата. Повторите запись.",
    "review_recording": "Уточните качество записи или запишите двигатель повторно.",
}


def present_result(result: DiagnosticResult) -> SessionView:
    state: SessionState
    if result.status == "check_failed" or result.audio_quality.status == "fail":
        state = "retry_recording"
    elif result.audio_quality.status == "unknown":
        state = "review_recording"
    else:
        state = result.status

    if state in ("retry_recording", "review_recording"):
        result = result.model_copy(
            update={"observations": [], "anomaly_code": None, "anomaly_score": None, "confidence": None}
        )
    return SessionView(
        diagnostic=result, state=state, message=MESSAGES[state], can_preview=state == "anomaly"
    )
