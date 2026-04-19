"""TDD tests for conversation router — start + streaming turn endpoints."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from ansari.routers.conversation_router import create_conversation_router
from ansari.services.conversation_service import TurnIndexMismatch


@pytest.fixture
def mock_db():
    db = MagicMock()
    db.validate_token.return_value = {"user_id": "u1", "type": "access"}
    return db


def _async_iter(items):
    async def gen():
        for i in items:
            yield i

    return gen()


@pytest.fixture
def mock_service():
    svc = MagicMock()
    svc.start = AsyncMock(
        return_value={
            "conversation_id": "c1",
            "opening_message": "Does God exist?",
            "max_turns": 5,
            "turn_index": 0,
        }
    )
    svc.next_turn = MagicMock(
        return_value=_async_iter(
            [
                {"type": "delta", "text": "Hel"},
                {"type": "delta", "text": "lo"},
                {"type": "end", "turn_index": 1},
            ]
        )
    )
    return svc


@pytest.fixture
def client(mock_db, mock_service):
    app = FastAPI()
    app.include_router(create_conversation_router(mock_db, mock_service))
    return TestClient(app)


@pytest.fixture
def auth_headers():
    return {"Authorization": "Bearer test-token"}


class TestStart:
    def test_starts_conversation(self, client, auth_headers, mock_service):
        resp = client.post(
            "/api/v2/training/conversation/start",
            json={"persona_id": "persona_atheist", "question_id": "q_god_exist"},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["conversation_id"] == "c1"
        assert data["opening_message"] == "Does God exist?"
        assert data["max_turns"] == 5
        mock_service.start.assert_awaited_once_with(
            "persona_atheist", "q_god_exist", user_id="u1"
        )

    def test_guest_can_start(self, client, mock_db, mock_service):
        mock_db.validate_token.side_effect = HTTPException(status_code=401, detail="x")
        resp = client.post(
            "/api/v2/training/conversation/start",
            json={"persona_id": "persona_atheist", "question_id": "q_god_exist"},
        )
        assert resp.status_code == 200
        mock_service.start.assert_awaited_once_with(
            "persona_atheist", "q_god_exist", user_id=None
        )

    def test_invalid_persona(self, client, auth_headers, mock_service):
        mock_service.start.side_effect = ValueError("Persona not found")
        resp = client.post(
            "/api/v2/training/conversation/start",
            json={"persona_id": "nope", "question_id": "q_god_exist"},
            headers=auth_headers,
        )
        assert resp.status_code == 400


class TestTurnStreaming:
    def test_sse_stream(self, client, auth_headers):
        resp = client.post(
            "/api/v2/training/conversation/c1/turn",
            json={"trainee_text": "Because of fitrah", "turn_index": 0},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        body = resp.text
        # SSE frames should include the deltas + end event
        assert "event: message" in body
        assert "Hel" in body
        assert "event: end" in body

    def test_evaluation_event_in_stream(self, client, auth_headers, mock_service):
        mock_service.next_turn = MagicMock(
            return_value=_async_iter(
                [
                    {"type": "delta", "text": "ok"},
                    {
                        "type": "evaluation",
                        "evaluation": {"overall": 4.0, "xp_earned": 16, "new_xp_total": 16},
                    },
                ]
            )
        )
        resp = client.post(
            "/api/v2/training/conversation/c1/turn",
            json={"trainee_text": "final", "turn_index": 0, "final": True},
            headers=auth_headers,
        )
        body = resp.text
        assert "event: evaluation" in body
        assert "overall" in body

    def test_turn_index_mismatch_returns_409(self, client, auth_headers, mock_service):
        async def raise_mismatch():
            raise TurnIndexMismatch("bad index")
            yield

        mock_service.next_turn = MagicMock(return_value=raise_mismatch())
        resp = client.post(
            "/api/v2/training/conversation/c1/turn",
            json={"trainee_text": "x", "turn_index": 99},
            headers=auth_headers,
        )
        assert resp.status_code == 409

    def test_unknown_conversation_returns_404(self, client, auth_headers, mock_service):
        async def raise_keyerror():
            raise KeyError("nope")
            yield

        mock_service.next_turn = MagicMock(return_value=raise_keyerror())
        resp = client.post(
            "/api/v2/training/conversation/missing/turn",
            json={"trainee_text": "x", "turn_index": 0},
            headers=auth_headers,
        )
        assert resp.status_code == 404

    def test_non_streaming_fallback(self, client, auth_headers, mock_service):
        resp = client.post(
            "/api/v2/training/conversation/c1/turn?stream=false",
            json={"trainee_text": "x", "turn_index": 0},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["reply"] == "Hello"
        assert data["turn_index"] == 1

    def test_empty_text_rejected(self, client, auth_headers):
        resp = client.post(
            "/api/v2/training/conversation/c1/turn",
            json={"trainee_text": "   ", "turn_index": 0},
            headers=auth_headers,
        )
        assert resp.status_code == 422
