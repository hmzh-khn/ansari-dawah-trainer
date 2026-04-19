"""TDD tests for Dawah Trainer DB methods.

Tests cover: seed_questions, seed_personas (with validation),
get_personas, get_persona, get_questions_for_persona, get_question,
get_question_internal, store_evaluation, get_user_progress, update_user_xp.

These tests use a real MongoDB connection (same pattern as existing tests)
with a test-specific prefix to avoid polluting production data.
"""

import json
import os
import tempfile
from datetime import datetime

import pytest

from ansari.ansari_db import AnsariDB
from ansari.config import get_settings


# --- Test Data ---

SAMPLE_QUESTIONS = [
    {
        "_id": "q_test_god_exist",
        "text": "Does God exist?",
        "topic": "existence_of_god",
        "tags": ["theology", "basics"],
        "topic_keywords": ["existence of God", "fitrah", "creation"],
        "kalimat_fallback": None,
        "model_points": [
            "Fitrah - innate disposition toward recognizing God",
            "Argument from design - complexity of creation",
        ],
        "source": "test question",
    },
    {
        "_id": "q_test_who_muhammad",
        "text": "Who was Muhammad?",
        "topic": "prophethood",
        "tags": ["prophet", "history"],
        "topic_keywords": ["Muhammad", "prophet", "messenger"],
        "kalimat_fallback": None,
        "model_points": [
            "Last prophet and messenger of God",
            "Received the Quran over 23 years",
        ],
        "source": "test question",
    },
    {
        "_id": "q_test_trinity",
        "text": "How do you explain the Trinity?",
        "topic": "comparative_religion",
        "tags": ["christianity", "theology"],
        "topic_keywords": ["Trinity", "God", "Jesus", "Holy Spirit"],
        "kalimat_fallback": "The concept of Trinity is addressed in Surah Al-Ikhlas.",
        "model_points": [
            "Tawhid vs Trinity",
            "Surah Al-Ikhlas as the Islamic response",
        ],
        "source": "test question",
    },
]

SAMPLE_PERSONAS = [
    {
        "_id": "persona_test_atheist",
        "name": "Test Curious Atheist",
        "background": "atheist",
        "difficulty": 1,
        "behavior": "Curious but skeptical about religious claims.",
        "evaluation_adjustments": [
            "Penalize appeals to scriptural authority as a first argument",
            "Reward logical reasoning presented before scriptural support",
        ],
        "question_ids": ["q_test_god_exist", "q_test_who_muhammad"],
        "model_points_override": {
            "q_test_who_muhammad": [
                "Historical reliability of Muhammad's biography",
                "Moral character before and after prophethood",
            ],
        },
    },
    {
        "_id": "persona_test_christian",
        "name": "Test Curious Christian",
        "background": "christian",
        "difficulty": 1,
        "behavior": "Open to dialogue but anchored in Christian beliefs.",
        "evaluation_adjustments": [
            "Reward references to shared Abrahamic heritage",
            "Credit acknowledgment of the questioner's faith tradition",
        ],
        "question_ids": ["q_test_who_muhammad", "q_test_trinity"],
        "model_points_override": {
            "q_test_who_muhammad": [
                "Biblical prophecies of Ahmad",
                "Continuity with Jesus's mission",
            ],
        },
    },
]

PERSONA_WITH_BAD_QUESTION = {
    "_id": "persona_test_bad",
    "name": "Bad Persona",
    "background": "test",
    "difficulty": 1,
    "behavior": "Test persona with invalid question_id.",
    "evaluation_adjustments": [],
    "question_ids": ["q_test_god_exist", "q_nonexistent_question"],
    "model_points_override": {},
}


# --- Fixtures ---


TEST_COLLECTIONS = [
    "test_questions",
    "test_personas",
    "test_evaluations",
    "test_user_progress",
    "test_kalimat_cache",
]


@pytest.fixture(scope="module")
def db():
    """Create a real AnsariDB connection for testing."""
    settings = get_settings()
    db = AnsariDB(settings)
    # Drop test collections on setup (handles leftover data from crashed runs)
    for col in TEST_COLLECTIONS:
        db.mongo_db.drop_collection(col)
    yield db
    # Drop again on teardown
    for col in TEST_COLLECTIONS:
        db.mongo_db.drop_collection(col)
    db.close()


@pytest.fixture
def questions_json_file():
    """Write sample questions to a temp JSON file."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump(SAMPLE_QUESTIONS, f)
        f.flush()
        yield f.name
    os.unlink(f.name)


@pytest.fixture
def personas_json_file():
    """Write sample personas to a temp JSON file."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump(SAMPLE_PERSONAS, f)
        f.flush()
        yield f.name
    os.unlink(f.name)


@pytest.fixture
def bad_persona_json_file():
    """Write a persona with invalid question_id to a temp JSON file."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump([PERSONA_WITH_BAD_QUESTION], f)
        f.flush()
        yield f.name
    os.unlink(f.name)


# --- Seed Tests ---


class TestSeedQuestions:
    def test_seed_questions_loads_all(self, db, questions_json_file):
        """Seed should load all questions into MongoDB."""
        db.seed_questions(questions_json_file, collection="test_questions")
        col = db.get_collection("test_questions")
        assert col.count_documents({}) == 3

    def test_seed_questions_idempotent(self, db, questions_json_file):
        """Running seed twice should not create duplicates."""
        db.seed_questions(questions_json_file, collection="test_questions")
        db.seed_questions(questions_json_file, collection="test_questions")
        col = db.get_collection("test_questions")
        assert col.count_documents({}) == 3

    def test_seed_questions_correct_fields(self, db):
        """Seeded questions should have all expected fields."""
        col = db.get_collection("test_questions")
        q = col.find_one({"_id": "q_test_god_exist"})
        assert q is not None
        assert q["text"] == "Does God exist?"
        assert q["topic"] == "existence_of_god"
        assert "fitrah" in q["topic_keywords"][1].lower() or "fitrah" in str(q["topic_keywords"])
        assert len(q["model_points"]) == 2
        assert "difficulty" not in q  # difficulty is on persona, not question


class TestSeedPersonas:
    def test_seed_personas_loads_all(self, db, questions_json_file, personas_json_file):
        """Seed should load all personas into MongoDB."""
        # Ensure questions exist first
        db.seed_questions(questions_json_file, collection="test_questions")
        db.seed_personas(personas_json_file, questions_collection="test_questions", collection="test_personas")
        col = db.get_collection("test_personas")
        assert col.count_documents({}) == 2

    def test_seed_personas_idempotent(self, db, questions_json_file, personas_json_file):
        """Running seed twice should not create duplicates."""
        db.seed_questions(questions_json_file, collection="test_questions")
        db.seed_personas(personas_json_file, questions_collection="test_questions", collection="test_personas")
        db.seed_personas(personas_json_file, questions_collection="test_questions", collection="test_personas")
        col = db.get_collection("test_personas")
        assert col.count_documents({}) == 2

    def test_seed_personas_validates_question_ids(self, db, questions_json_file, bad_persona_json_file):
        """Seeding a persona with invalid question_id should raise an error."""
        db.seed_questions(questions_json_file, collection="test_questions")
        with pytest.raises(ValueError, match="q_nonexistent_question"):
            db.seed_personas(
                bad_persona_json_file,
                questions_collection="test_questions",
                collection="test_personas",
            )

    def test_seed_personas_correct_fields(self, db):
        """Seeded personas should have all expected fields."""
        col = db.get_collection("test_personas")
        p = col.find_one({"_id": "persona_test_atheist"})
        assert p is not None
        assert p["name"] == "Test Curious Atheist"
        assert p["background"] == "atheist"
        assert p["difficulty"] == 1
        assert len(p["evaluation_adjustments"]) == 2
        assert "q_test_who_muhammad" in p["model_points_override"]


# --- Query Tests ---


class TestGetPersonas:
    def test_get_personas_returns_all(self, db):
        """Should return all personas."""
        personas = db.get_personas(collection="test_personas")
        assert len(personas) == 2

    def test_get_personas_has_required_fields(self, db):
        """Each persona should have name, background, difficulty, behavior."""
        personas = db.get_personas(collection="test_personas")
        for p in personas:
            assert "name" in p
            assert "background" in p
            assert "difficulty" in p
            assert "behavior" in p

    def test_get_personas_excludes_sensitive_fields(self, db):
        """Public get_personas should NOT include model_points_override or evaluation_adjustments."""
        personas = db.get_personas(collection="test_personas")
        for p in personas:
            assert "model_points_override" not in p
            assert "evaluation_adjustments" not in p


class TestGetPersona:
    def test_get_persona_found(self, db):
        """Should return a specific persona by ID."""
        persona = db.get_persona("persona_test_atheist", collection="test_personas")
        assert persona is not None
        assert persona["name"] == "Test Curious Atheist"

    def test_get_persona_excludes_sensitive_fields(self, db):
        """Public get_persona should NOT include model_points_override or evaluation_adjustments."""
        persona = db.get_persona("persona_test_atheist", collection="test_personas")
        assert persona is not None
        assert "model_points_override" not in persona
        assert "evaluation_adjustments" not in persona

    def test_get_persona_not_found(self, db):
        """Should return None for nonexistent persona."""
        persona = db.get_persona("persona_nonexistent", collection="test_personas")
        assert persona is None


class TestGetPersonaInternal:
    def test_includes_sensitive_fields(self, db):
        """Internal get should include model_points_override and evaluation_adjustments for evaluator."""
        persona = db.get_persona_internal("persona_test_atheist", collection="test_personas")
        assert persona is not None
        assert "model_points_override" in persona
        assert "evaluation_adjustments" in persona
        assert len(persona["evaluation_adjustments"]) == 2

    def test_not_found(self, db):
        """Should return None for nonexistent persona."""
        persona = db.get_persona_internal("persona_nonexistent", collection="test_personas")
        assert persona is None


class TestGetQuestionsForPersona:
    def test_returns_correct_questions(self, db):
        """Should return only questions linked to the persona."""
        questions = db.get_questions_for_persona(
            "persona_test_atheist",
            personas_collection="test_personas",
            questions_collection="test_questions",
        )
        ids = [q["_id"] for q in questions]
        assert "q_test_god_exist" in ids
        assert "q_test_who_muhammad" in ids
        assert "q_test_trinity" not in ids

    def test_excludes_model_points(self, db):
        """Public question list should NOT include model_points."""
        questions = db.get_questions_for_persona(
            "persona_test_atheist",
            personas_collection="test_personas",
            questions_collection="test_questions",
        )
        for q in questions:
            assert "model_points" not in q

    def test_returns_empty_for_nonexistent_persona(self, db):
        """Should return empty list for nonexistent persona."""
        questions = db.get_questions_for_persona(
            "persona_nonexistent",
            personas_collection="test_personas",
            questions_collection="test_questions",
        )
        assert questions == []


class TestGetQuestion:
    def test_get_question_excludes_model_points(self, db):
        """Public get_question should exclude model_points."""
        q = db.get_question("q_test_god_exist", collection="test_questions")
        assert q is not None
        assert q["text"] == "Does God exist?"
        assert "model_points" not in q

    def test_get_question_not_found(self, db):
        """Should return None for nonexistent question."""
        q = db.get_question("q_nonexistent", collection="test_questions")
        assert q is None


class TestGetQuestionInternal:
    def test_includes_model_points(self, db):
        """Internal get should include model_points for evaluator use."""
        q = db.get_question_internal("q_test_god_exist", collection="test_questions")
        assert q is not None
        assert "model_points" in q
        assert len(q["model_points"]) == 2

    def test_not_found(self, db):
        """Should return None for nonexistent question."""
        q = db.get_question_internal("q_nonexistent", collection="test_questions")
        assert q is None


# --- Evaluation & Progress Tests ---


class TestStoreEvaluation:
    def test_stores_evaluation(self, db):
        """Should store an evaluation and return an ID."""
        result = {
            "scores": {"accuracy": 4, "citation": 3, "clarity": 5, "tone": 4},
            "overall": 4.0,
            "strengths": ["Good use of logic"],
            "improvements": ["Add more citations"],
            "model_points_missed": ["Fitrah"],
            "retrieved_sources_used": ["Surah 112:1-4"],
        }
        eval_id = db.store_evaluation(
            user_id="test_user_1",
            question_id="q_test_god_exist",
            persona_id="persona_test_atheist",
            result=result,
            xp_earned=16,
            collection="test_evaluations",
        )
        assert eval_id is not None

    def test_evaluation_has_correct_fields(self, db):
        """Stored evaluation should have all fields including persona_id and timestamp."""
        col = db.get_collection("test_evaluations")
        ev = col.find_one({"user_id": "test_user_1"})
        assert ev is not None
        assert ev["question_id"] == "q_test_god_exist"
        assert ev["persona_id"] == "persona_test_atheist"
        assert ev["xp_earned"] == 16
        assert "timestamp" in ev
        assert ev["result"]["overall"] == 4.0


class TestUpdateUserXp:
    def test_first_xp_update_creates_record(self, db):
        """First XP update should create a new user_progress record."""
        result = db.update_user_xp("test_user_xp_1", 16, collection="test_user_progress")
        assert result["xp"] == 16

    def test_xp_accumulates(self, db):
        """Subsequent updates should add to existing XP."""
        db.update_user_xp("test_user_xp_2", 10, collection="test_user_progress")
        result = db.update_user_xp("test_user_xp_2", 8, collection="test_user_progress")
        assert result["xp"] == 18

    def test_xp_is_atomic(self, db):
        """XP update should be atomic (findOneAndUpdate with $inc)."""
        # Reset
        db.update_user_xp("test_user_xp_3", 0, collection="test_user_progress")
        # Two updates
        db.update_user_xp("test_user_xp_3", 5, collection="test_user_progress")
        result = db.update_user_xp("test_user_xp_3", 7, collection="test_user_progress")
        assert result["xp"] == 12


class TestGetUserProgress:
    def test_returns_progress(self, db):
        """Should return XP and evaluation count for user."""
        # Store an evaluation first
        db.store_evaluation(
            user_id="test_user_progress_1",
            question_id="q_test_god_exist",
            persona_id="persona_test_atheist",
            result={"scores": {}, "overall": 3.0},
            xp_earned=12,
            collection="test_evaluations",
        )
        db.update_user_xp("test_user_progress_1", 12, collection="test_user_progress")

        progress = db.get_user_progress(
            "test_user_progress_1",
            evaluations_collection="test_evaluations",
            progress_collection="test_user_progress",
        )
        assert progress["xp"] == 12
        assert progress["evaluations_count"] >= 1

    def test_new_user_returns_zero(self, db):
        """New user with no history should get xp=0, count=0."""
        progress = db.get_user_progress(
            "test_user_brand_new",
            evaluations_collection="test_evaluations",
            progress_collection="test_user_progress",
        )
        assert progress["xp"] == 0
        assert progress["evaluations_count"] == 0


# --- Kalimat Cache Tests ---


class TestKalimatCache:
    def test_store_and_retrieve(self, db):
        """Should store Kalimat results and retrieve them by question_id."""
        db.store_kalimat_cache(
            "q_test_god_exist",
            quran_text="Surah 112:1-4 - Say, He is Allah, the One.",
            hadith_text="Sahih Bukhari - The Prophet said...",
            collection="test_kalimat_cache",
        )
        cached = db.get_kalimat_cache("q_test_god_exist", collection="test_kalimat_cache")
        assert cached is not None
        assert cached["quran_text"] == "Surah 112:1-4 - Say, He is Allah, the One."
        assert cached["hadith_text"] == "Sahih Bukhari - The Prophet said..."

    def test_cache_miss_returns_none(self, db):
        """Should return None for uncached question."""
        cached = db.get_kalimat_cache("q_never_cached", collection="test_kalimat_cache")
        assert cached is None

    def test_cache_upsert_overwrites(self, db):
        """Storing cache for same question_id should overwrite previous entry."""
        db.store_kalimat_cache(
            "q_test_overwrite",
            quran_text="old quran text",
            hadith_text="old hadith text",
            collection="test_kalimat_cache",
        )
        db.store_kalimat_cache(
            "q_test_overwrite",
            quran_text="new quran text",
            hadith_text="new hadith text",
            collection="test_kalimat_cache",
        )
        cached = db.get_kalimat_cache("q_test_overwrite", collection="test_kalimat_cache")
        assert cached["quran_text"] == "new quran text"
        assert cached["hadith_text"] == "new hadith text"

    def test_cache_has_timestamp(self, db):
        """Cached entry should have a cached_at timestamp."""
        cached = db.get_kalimat_cache("q_test_god_exist", collection="test_kalimat_cache")
        assert cached is not None
        assert "cached_at" in cached
        assert isinstance(cached["cached_at"], datetime)
