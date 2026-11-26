from collections.abc import Callable

from app.diagnostics.models import Answer, DiagnosticResult

# Заключение по пригодному отклонению. Вызывается только для `state=anomaly`.
Assessor = Callable[[DiagnosticResult], Answer]


def abstaining_assessor(result: DiagnosticResult) -> Answer:
    """Заключение без базы руководств: рекомендация остаётся неопределённой."""
    return Answer(
        result_id=result.result_id,
        disposition="abstain",
        message="Источники для этого отклонения не подключены. Оцените двигатель вручную.",
        claims=[],
        citations=[],
    )
