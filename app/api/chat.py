from functools import cache
from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.chat import ChatAgent, ChatReply, ChatTurn
from app.agent.settings import knowledge_from_env, llm_from_env, timeout_from_env
from app.api.session_context import require_current
from app.diagnostics.adapter import DiagnosticAdapter
from app.diagnostics.assessment import Assessor
from app.diagnostics.models import NonBlank
from app.storage.snapshots import SnapshotStore

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Turn(ChatTurn):
    model_config = ConfigDict(extra="forbid")

    content: Text


class ChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_id: NonBlank
    message: Text
    history: Annotated[list[Turn], Field(max_length=20)] = []


@cache
def chat_agent() -> ChatAgent:
    """Агент из переменных окружения. В тестах и при сборке приложения подменяется через `dependency_overrides`."""
    return ChatAgent(llm_from_env(), knowledge_from_env(), timeout=timeout_from_env())


def chat_router(adapter: DiagnosticAdapter, store: SnapshotStore, assessor: Assessor) -> APIRouter:
    router = APIRouter(tags=["Агент"])

    @router.post("/api/vehicles/{vehicle_id}/sessions/{session_id}/chat")
    async def chat(
        vehicle_id: str, session_id: str, body: ChatInput, agent: Annotated[ChatAgent, Depends(chat_agent)]
    ) -> ChatReply:
        result = await run_in_threadpool(require_current, adapter, store, vehicle_id, session_id, body.result_id)
        return await agent.reply(adapter, store, assessor, result, body.message, list(body.history))

    return router
