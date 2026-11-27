from collections.abc import Callable
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, StringConstraints

from app.api.errors import request_not_allowed
from app.api.session_context import require_current
from app.diagnostics.adapter import DiagnosticAdapter
from app.diagnostics.answers import Composer, compose_verbatim
from app.diagnostics.models import Answer, DiagnosticResult, NonBlank
from app.diagnostics.presentation import session_state
from app.diagnostics.questions import answer_question
from app.knowledge.answer import cards_answer
from app.knowledge.measured import measured_verdict, measurement_question
from app.knowledge.spelling import correct_question
from app.knowledge.registry import KnowledgeStore
from app.storage.snapshots import SnapshotStore

ManualAnswerer = Callable[[KnowledgeStore, DiagnosticResult, str], Answer]

BLOCKED = {
    "retry_recording": "По этой записи вопросы недоступны. Повторите запись.",
    "review_recording": "Вопросы станут доступны после проверки качества записи или повторной записи.",
}


class QuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_id: NonBlank
    question: Annotated[str, StringConstraints(pattern=r"\S", max_length=1000)]


def manual_answerer(
    cards_path: Path | None, compose: Composer = compose_verbatim, fix_typos: bool = True
) -> ManualAnswerer:
    """Ответ по руководствам для маршрута вопросов и для запасного пути чата: один и тот же.

    Замер сравнивается с нормативом карточки B1 или с допуском в выдержке.
    На остальные вопросы отвечает ответчик по руководству: он знает сессию, отклонение и отвечает короткой
    дословной выдержкой. Если он отказал, вопрос получают карточки проверенных фактов (B1):
    они знают формулировки, которых нет в тексте руководства («ГБЦ», «на последнем проходе»).
    Уточнение ответчика карточки не перебивают.

    Перед этим в вопросе исправляются опечатки и неверная раскладка по словарю руководств
    этой модели. Если вопрос изменён, ответ начинается с того, как он понят.
    """

    def respond(knowledge: KnowledgeStore, result: DiagnosticResult, question: str) -> Answer:
        if not fix_typos:
            return decide(knowledge, result, question)
        fixed, changes = correct_question(knowledge, result.engine_model, question)
        answer = decide(knowledge, result, fixed)
        if not changes:
            return answer
        return answer.model_copy(update={"message": f"Вопрос понят как: «{fixed}». {answer.message}"})

    def decide(knowledge: KnowledgeStore, result: DiagnosticResult, question: str) -> Answer:
        compared = measured_verdict(knowledge, cards_path, result.engine_model, question)
        if compared is not None:
            return Answer(result_id=result.result_id, **compared)
        answer = answer_question(knowledge, result, measurement_question(question), compose)
        if answer.disposition != "abstain" or cards_path is None:
            return answer
        by_card = cards_answer(knowledge, cards_path, result.engine_model, question)
        # Отказ карточки («условие вне норматива») ничего не добавляет к отказу ответчика.
        if by_card is None or by_card["disposition"] == "abstain":
            return answer
        return Answer(result_id=result.result_id, **by_card)

    return respond


def question_router(
    adapter: DiagnosticAdapter,
    store: SnapshotStore,
    knowledge: KnowledgeStore,
    compose: Composer = compose_verbatim,
    cards_path: Path | None = None,
) -> APIRouter:
    router = APIRouter(prefix="/api/vehicles", tags=["Вопросы механика"])

    @router.post("/{vehicle_id}/sessions/{session_id}/questions")
    def ask(vehicle_id: str, session_id: str, request: QuestionRequest) -> Answer:
        result = require_current(adapter, store, vehicle_id, session_id, request.result_id)
        state = session_state(result)
        if state in BLOCKED:
            raise request_not_allowed(BLOCKED[state])
        return manual_answerer(cards_path, compose)(knowledge, result, request.question)

    return router
