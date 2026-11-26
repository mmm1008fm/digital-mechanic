from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, StringConstraints

from app.api.errors import request_not_allowed
from app.api.session_context import require_current
from app.diagnostics.adapter import DiagnosticAdapter
from app.diagnostics.answers import Composer, compose_verbatim
from app.diagnostics.models import Answer, NonBlank
from app.diagnostics.presentation import session_state
from app.diagnostics.questions import answer_question
from app.knowledge.registry import KnowledgeStore
from app.storage.snapshots import SnapshotStore

BLOCKED = {
    "retry_recording": "По этой записи вопросы недоступны. Повторите запись.",
    "review_recording": "Вопросы станут доступны после проверки качества записи или повторной записи.",
}


class QuestionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_id: NonBlank
    question: Annotated[str, StringConstraints(pattern=r"\S", max_length=1000)]


def question_router(
    adapter: DiagnosticAdapter,
    store: SnapshotStore,
    knowledge: KnowledgeStore,
    compose: Composer = compose_verbatim,
) -> APIRouter:
    router = APIRouter(prefix="/api/vehicles", tags=["Вопросы механика"])

    @router.post("/{vehicle_id}/sessions/{session_id}/questions")
    def ask(vehicle_id: str, session_id: str, request: QuestionRequest) -> Answer:
        result = require_current(adapter, store, vehicle_id, session_id, request.result_id)
        state = session_state(result)
        if state in BLOCKED:
            raise request_not_allowed(BLOCKED[state])
        return answer_question(knowledge, result, request.question, compose)

    return router
