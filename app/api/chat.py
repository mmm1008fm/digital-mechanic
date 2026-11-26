from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.agent.chat import ChatAgent, ChatReply, ChatTurn
from app.api.session_context import require_current
from app.diagnostics.models import NonBlank
from app.workorders.context import Actor, current_actor

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Turn(ChatTurn):
    model_config = ConfigDict(extra="forbid")

    content: Text


class ChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result_id: NonBlank
    message: Text
    history: Annotated[list[Turn], Field(max_length=20)] = []


def chat_router(agent: ChatAgent) -> APIRouter:
    router = APIRouter(tags=["Агент"])

    @router.post("/api/vehicles/{vehicle_id}/sessions/{session_id}/chat")
    async def chat(
        vehicle_id: str, session_id: str, body: ChatInput, actor: Annotated[Actor, Depends(current_actor)]
    ) -> ChatReply:
        result = await run_in_threadpool(
            require_current, agent.adapter, agent.snapshots, vehicle_id, session_id, body.result_id
        )
        return await agent.reply(actor, result, body.message, list(body.history))

    return router
