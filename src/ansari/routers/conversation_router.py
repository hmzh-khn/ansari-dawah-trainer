"""FastAPI router for Dawah Trainer Conversation Mode (multi-turn streaming dialogue)."""

import json
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from ansari.ansari_db import AnsariDB
from ansari.ansari_logger import get_logger
from ansari.routers.training_router import MAX_ANSWER_LENGTH
from ansari.services.conversation_service import ConversationService, TurnIndexMismatch

logger = get_logger(__name__)


class StartRequest(BaseModel):
    persona_id: str
    question_id: str


class TurnRequest(BaseModel):
    trainee_text: str = Field(..., max_length=MAX_ANSWER_LENGTH)
    turn_index: int = Field(..., ge=0)
    final: bool = False

    @field_validator("trainee_text")
    @classmethod
    def not_empty(cls, v):
        if not v.strip():
            raise ValueError("trainee_text must not be empty")
        return v


def _sse_frame(event: str, data: dict | str) -> str:
    payload = data if isinstance(data, str) else json.dumps(data)
    return f"event: {event}\ndata: {payload}\n\n"


def create_conversation_router(db: AnsariDB, service: ConversationService) -> APIRouter:
    router = APIRouter(prefix="/api/v2/training/conversation", tags=["training"])

    def get_optional_user(request: Request) -> Optional[dict]:
        try:
            return db.validate_token(request)
        except Exception:
            return None

    @router.post("/start")
    async def start_conversation(
        req: StartRequest,
        token_params: Optional[dict] = Depends(get_optional_user),
    ):
        user_id = token_params["user_id"] if token_params else None
        try:
            return await service.start(req.persona_id, req.question_id, user_id=user_id)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @router.post("/{conversation_id}/turn")
    async def turn(
        conversation_id: str,
        req: TurnRequest,
        stream: bool = Query(default=True),
        token_params: Optional[dict] = Depends(get_optional_user),
    ):
        if not stream:
            return await _run_non_streaming(service, conversation_id, req)

        async def event_stream():
            try:
                async for ev in service.next_turn(
                    conversation_id, req.trainee_text, req.turn_index, final=req.final
                ):
                    if ev["type"] == "delta":
                        yield _sse_frame("message", {"text": ev["text"]})
                    elif ev["type"] == "end":
                        yield _sse_frame("end", {"turn_index": ev["turn_index"]})
                    elif ev["type"] == "evaluation":
                        yield _sse_frame("evaluation", ev["evaluation"])
            except TurnIndexMismatch as e:
                yield _sse_frame("error", {"code": "turn_index_mismatch", "detail": str(e)})
            except KeyError as e:
                yield _sse_frame("error", {"code": "not_found", "detail": str(e)})
            except Exception as e:
                logger.error(f"Conversation turn failed: {e}", exc_info=True)
                yield _sse_frame("error", {"code": "internal", "detail": "Turn failed"})

        # Pre-flight: peek at the first event to surface 404/409 as proper HTTP statuses.
        # We do this by creating the iterator and grabbing one event before constructing the response.
        iterator = service.next_turn(
            conversation_id, req.trainee_text, req.turn_index, final=req.final
        )
        try:
            first = await iterator.__anext__()
        except TurnIndexMismatch as e:
            raise HTTPException(status_code=409, detail=str(e))
        except KeyError:
            raise HTTPException(status_code=404, detail="Conversation not found")
        except StopAsyncIteration:
            first = None
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.error(f"Conversation turn failed: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail="Turn failed")

        async def replay_stream():
            if first is not None:
                yield _format(first)
            try:
                async for ev in iterator:
                    yield _format(ev)
            except Exception as e:
                logger.error(f"Conversation turn stream failed: {e}", exc_info=True)
                yield _sse_frame("error", {"code": "internal", "detail": "Turn failed"})

        headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
        return StreamingResponse(replay_stream(), media_type="text/event-stream", headers=headers)

    return router


def _format(ev: dict) -> str:
    if ev["type"] == "delta":
        return _sse_frame("message", {"text": ev["text"]})
    if ev["type"] == "end":
        return _sse_frame("end", {"turn_index": ev["turn_index"]})
    if ev["type"] == "evaluation":
        return _sse_frame("evaluation", ev["evaluation"])
    return _sse_frame("error", {"code": "unknown_event", "detail": str(ev)})


async def _run_non_streaming(
    service: ConversationService, conversation_id: str, req: TurnRequest
) -> JSONResponse:
    parts: list[str] = []
    final_event: dict = {}
    evaluation: dict | None = None
    try:
        async for ev in service.next_turn(
            conversation_id, req.trainee_text, req.turn_index, final=req.final
        ):
            if ev["type"] == "delta":
                parts.append(ev["text"])
            elif ev["type"] == "end":
                final_event = ev
            elif ev["type"] == "evaluation":
                evaluation = ev["evaluation"]
    except TurnIndexMismatch as e:
        raise HTTPException(status_code=409, detail=str(e))
    except KeyError:
        raise HTTPException(status_code=404, detail="Conversation not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    body = {
        "reply": "".join(parts),
        "turn_index": final_event.get("turn_index", req.turn_index + 1),
    }
    if evaluation is not None:
        body["evaluation"] = evaluation
    return JSONResponse(body)
