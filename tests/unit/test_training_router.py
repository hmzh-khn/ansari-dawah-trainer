"""TDD tests for training router — API endpoints for Dawah Trainer.

Tests use FastAPI TestClient with mocked DB and evaluator dependencies.
Covers: personas list, persona questions, evaluate, progress, health.
"""

from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from ansari.routers.training_router import MAX_ANSWER_LENGTH, create_training_router

# --- Test Data ---

SAMPLE_PERSONAS = [
    {
        "_id": "persona_atheist",
        "name": "Curious Atheist",
        "background": "atheist",
        "difficulty": 1,
        "behavior": "Curious but skeptical.",
    },
    {
        "_id": "persona_christian",
        "name": "Curious Christian",
        "background": "christian",
        "difficulty": 1,
        "behavior": "Open to dialogue.",
    },
]

SAMPLE_PERSONA_INTERNAL = {
    "_id": "persona_atheist",
    "name": "Curious Atheist",
    "background": "atheist",
    "difficulty": 1,
    "behavior": "Curious but skeptical.",
    "evaluation_adjustments": ["Penalize scriptural authority as first argument"],
    "question_ids": ["q_god_exist", "q_who_muhammad"],
    "model_points_override": {},
}

SAMPLE_QUESTIONS = [
    {"_id": "q_god_exist", "text": "Does God exist?", "topic": "existence_of_god", "tags": ["theology"]},
    {"_id": "q_who_muhammad", "text": "Who was Muhammad?", "topic": "prophethood", "tags": ["prophet"]},
]

SAMPLE_QUESTION_INTERNAL = {
    "_id": "q_god_exist",
    "text": "Does God exist?",
    "topic": "existence_of_god",
    "tags": ["theology"],
    "model_points": ["Fitrah", "Argument from design"],
}

SAMPLE_EVAL_RESULT = {
    "scores": {"accuracy": 4, "citation": 3, "clarity": 5, "tone": 4},
    "overall": 4.0,
    "strengths": ["Good logic"],
    "improvements": ["Add citations"],
    "model_points_missed": ["Fitrah"],
    "retrieved_sources_used": ["Surah 112:1-4"],
}


# --- Fixtures ---


@pytest.fixture
def mock_db():
    db = MagicMock()
    db.get_personas.return_value = SAMPLE_PERSONAS
    db.get_persona.return_value = SAMPLE_PERSONAS[0]
    db.get_persona_internal.return_value = SAMPLE_PERSONA_INTERNAL
    db.get_questions_for_persona.return_value = SAMPLE_QUESTIONS
    db.get_question_internal.return_value = SAMPLE_QUESTION_INTERNAL
    db.store_evaluation.return_value = "eval_123"
    db.update_user_xp.return_value = {"xp": 16}
    db.get_user_progress.return_value = {"xp": 32, "evaluations_count": 3}
    db.validate_token.return_value = {"user_id": "test_user_1", "type": "access"}
    return db


@pytest.fixture
def mock_evaluator():
    evaluator = MagicMock()
    evaluator.evaluate.return_value = SAMPLE_EVAL_RESULT
    return evaluator


@pytest.fixture
def client(mock_db, mock_evaluator):
    app = FastAPI()
    router = create_training_router(mock_db, mock_evaluator)
    app.include_router(router)
    return TestClient(app)


@pytest.fixture
def auth_headers():
    return {"Authorization": "Bearer test-token"}


# --- GET /personas ---


class TestListPersonas:
    def test_returns_all_personas(self, client):
        resp = client.get("/api/v2/training/personas")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2
        assert data[0]["name"] == "Curious Atheist"

    def test_no_auth_required(self, client):
        """Persona list should be public — no auth needed."""
        resp = client.get("/api/v2/training/personas")
        assert resp.status_code == 200


# --- GET /personas/{id}/questions ---


class TestGetPersonaQuestions:
    def test_returns_questions(self, client):
        resp = client.get("/api/v2/training/personas/persona_atheist/questions")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data) == 2
        assert data[0]["text"] == "Does God exist?"

    def test_persona_not_found(self, client, mock_db):
        mock_db.get_persona.return_value = None
        resp = client.get("/api/v2/training/personas/nonexistent/questions")
        assert resp.status_code == 404

    def test_no_model_points_in_response(self, client):
        """Questions returned should not include model_points."""
        resp = client.get("/api/v2/training/personas/persona_atheist/questions")
        data = resp.json()
        for q in data:
            assert "model_points" not in q


# --- POST /evaluate ---


class TestEvaluate:
    def test_returns_evaluation(self, client, auth_headers, mock_db):
        resp = client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_god_exist", "persona_id": "persona_atheist", "trainee_answer": "God exists because..."},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["scores"]["accuracy"] == 4
        assert data["overall"] == 4.0
        assert "xp_earned" in data
        assert "new_xp_total" in data

    def test_xp_calculation(self, client, auth_headers, mock_db):
        """XP should be overall_score * BASE_XP (4)."""
        resp = client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_god_exist", "persona_id": "persona_atheist", "trainee_answer": "test"},
            headers=auth_headers,
        )
        data = resp.json()
        # overall=4.0, BASE_XP=4, so xp_earned = 16
        assert data["xp_earned"] == 16

    def test_stores_evaluation_and_updates_xp(self, client, auth_headers, mock_db):
        """Should call store_evaluation and update_user_xp."""
        client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_god_exist", "persona_id": "persona_atheist", "trainee_answer": "test"},
            headers=auth_headers,
        )
        mock_db.store_evaluation.assert_called_once()
        mock_db.update_user_xp.assert_called_once()

    def test_persona_not_found(self, client, auth_headers, mock_db):
        mock_db.get_persona_internal.return_value = None
        resp = client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_god_exist", "persona_id": "nonexistent", "trainee_answer": "test"},
            headers=auth_headers,
        )
        assert resp.status_code == 404

    def test_question_not_in_persona(self, client, auth_headers, mock_db):
        """Question ID not in persona's question_ids should return 400."""
        resp = client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_not_linked", "persona_id": "persona_atheist", "trainee_answer": "test"},
            headers=auth_headers,
        )
        assert resp.status_code == 400

    def test_question_not_found(self, client, auth_headers, mock_db):
        mock_db.get_question_internal.return_value = None
        resp = client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_god_exist", "persona_id": "persona_atheist", "trainee_answer": "test"},
            headers=auth_headers,
        )
        assert resp.status_code == 404

    def test_empty_answer_rejected(self, client, auth_headers):
        resp = client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_god_exist", "persona_id": "persona_atheist", "trainee_answer": ""},
            headers=auth_headers,
        )
        assert resp.status_code == 422

    def test_oversized_answer_rejected(self, client, auth_headers):
        """Answer exceeding MAX_ANSWER_LENGTH should return 422."""
        resp = client.post(
            "/api/v2/training/evaluate",
            json={
                "question_id": "q_god_exist",
                "persona_id": "persona_atheist",
                "trainee_answer": "x" * (MAX_ANSWER_LENGTH + 1),
            },
            headers=auth_headers,
        )
        assert resp.status_code == 422

    def test_unauthenticated_evaluate_succeeds_without_xp(self, client, mock_db):
        """Evaluate is open to guests — they get scored but no XP is persisted."""
        mock_db.validate_token.side_effect = HTTPException(status_code=401, detail="Unauthorized")
        resp = client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_god_exist", "persona_id": "persona_atheist", "trainee_answer": "test"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["new_xp_total"] == 0
        # Guests do not write to evaluations or user_progress collections
        mock_db.store_evaluation.assert_not_called()
        mock_db.update_user_xp.assert_not_called()

    def test_xp_clamped_when_overall_exceeds_5(self, client, auth_headers, mock_evaluator, mock_db):
        """XP should be clamped even if evaluator returns overall > 5."""
        mock_evaluator.evaluate.return_value = {**SAMPLE_EVAL_RESULT, "overall": 10.0}
        resp = client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_god_exist", "persona_id": "persona_atheist", "trainee_answer": "test"},
            headers=auth_headers,
        )
        data = resp.json()
        # Clamped to 5.0 * 4 = 20
        assert data["xp_earned"] == 20

    def test_xp_clamped_when_overall_negative(self, client, auth_headers, mock_evaluator, mock_db):
        """XP should be 0 if evaluator returns negative overall."""
        mock_evaluator.evaluate.return_value = {**SAMPLE_EVAL_RESULT, "overall": -1.0}
        resp = client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_god_exist", "persona_id": "persona_atheist", "trainee_answer": "test"},
            headers=auth_headers,
        )
        data = resp.json()
        assert data["xp_earned"] == 0

    def test_error_messages_do_not_leak_ids(self, client, auth_headers, mock_db):
        """Error messages should not echo back internal IDs."""
        mock_db.get_persona_internal.return_value = None
        resp = client.post(
            "/api/v2/training/evaluate",
            json={"question_id": "q_god_exist", "persona_id": "secret_id_123", "trainee_answer": "test"},
            headers=auth_headers,
        )
        assert "secret_id_123" not in resp.json()["detail"]


# --- GET /progress ---


class TestGetProgress:
    def test_returns_progress(self, client, auth_headers):
        resp = client.get("/api/v2/training/progress", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["xp"] == 32
        assert data["evaluations_count"] == 3

    def test_requires_auth(self, client, mock_db):
        """Progress endpoint should require authentication."""
        mock_db.validate_token.side_effect = HTTPException(status_code=401, detail="Unauthorized")
        resp = client.get("/api/v2/training/progress")
        assert resp.status_code == 401


# --- GET /health ---


class TestHealth:
    def test_returns_status(self, client):
        resp = client.get("/api/v2/training/health")
        assert resp.status_code == 200
        data = resp.json()
        assert "status" in data
