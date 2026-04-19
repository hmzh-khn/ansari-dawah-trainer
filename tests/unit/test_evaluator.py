"""TDD tests for DawahEvaluator — the core evaluation pipeline.

Tests mock Kalimat (SearchQuran/SearchHadith) and Claude API to verify:
- Pipeline returns valid structured JSON with all required fields
- model_points_override resolution (persona override vs question default)
- Query building from question text + topic_keywords
- JSON parsing (clean, markdown-fenced, invalid with retry)
- Kalimat caching (cache miss -> store, cache hit -> skip API)
- Kalimat failure with kalimat_fallback
- Persona context appears in the user message sent to Claude
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from ansari.services.evaluator import DawahEvaluator


# --- Test Data ---

SAMPLE_QUESTION = {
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
}

QUESTION_WITH_FALLBACK = {
    "_id": "q_test_suffering",
    "text": "Does suffering disprove God?",
    "topic": "problem_of_evil",
    "tags": ["theology", "philosophy"],
    "topic_keywords": ["suffering", "evil", "problem of evil"],
    "kalimat_fallback": "The Quran addresses suffering as a test (Surah Al-Baqarah 2:155-157).",
    "model_points": [
        "Life is a test",
        "God's wisdom is beyond human comprehension",
    ],
}

ATHEIST_PERSONA = {
    "_id": "persona_test_atheist",
    "name": "Test Curious Atheist",
    "background": "atheist",
    "difficulty": 1,
    "behavior": "Curious but skeptical about religious claims.",
    "evaluation_adjustments": [
        "Penalize appeals to scriptural authority as a first argument",
        "Reward logical reasoning presented before scriptural support",
    ],
    "question_ids": ["q_test_god_exist"],
    "model_points_override": {
        "q_test_god_exist": [
            "God as the uncaused first cause",
            "The concept of God in Islam is rational and logically coherent",
        ],
    },
}

CHRISTIAN_PERSONA = {
    "_id": "persona_test_christian",
    "name": "Test Curious Christian",
    "background": "christian",
    "difficulty": 1,
    "behavior": "Open to dialogue but anchored in Christian beliefs.",
    "evaluation_adjustments": [
        "Reward references to shared Abrahamic heritage",
        "Penalize dismissive tone toward Christian beliefs",
    ],
    "question_ids": ["q_test_god_exist"],
    "model_points_override": {},
}

VALID_EVAL_RESPONSE = {
    "scores": {"accuracy": 4, "citation": 3, "clarity": 5, "tone": 4},
    "overall": 4.0,
    "strengths": ["Good use of logic", "Clear explanation"],
    "improvements": ["Add more citations"],
    "model_points_missed": ["Fitrah"],
    "retrieved_sources_used": ["Surah 112:1-4"],
}

SAMPLE_ANSWER = "God must exist because the universe had to come from somewhere. Nothing comes from nothing."


# --- Fixtures ---


def _make_claude_response(content: str):
    """Create a mock Claude API response."""
    mock_response = MagicMock()
    mock_content_block = MagicMock()
    mock_content_block.text = content
    mock_response.content = [mock_content_block]
    return mock_response


@pytest.fixture
def mock_db():
    """Mock AnsariDB with kalimat cache methods."""
    db = MagicMock()
    db.get_kalimat_cache.return_value = None  # cache miss by default
    db.store_kalimat_cache.return_value = None
    return db


@pytest.fixture
def mock_settings():
    """Mock Settings with required API keys."""
    settings = MagicMock()
    settings.KALEMAT_API_KEY.get_secret_value.return_value = "test-kalimat-key"
    settings.ANTHROPIC_API_KEY.get_secret_value.return_value = "test-anthropic-key"
    settings.ANTHROPIC_MODEL = "claude-sonnet-4-5"
    return settings


@pytest.fixture
def evaluator(mock_settings, mock_db):
    """Create a DawahEvaluator with mocked dependencies."""
    with (
        patch("ansari.services.evaluator.SearchQuran") as MockQuran,
        patch("ansari.services.evaluator.SearchHadith") as MockHadith,
        patch("ansari.services.evaluator.anthropic") as mock_anthropic,
    ):
        MockQuran.return_value.run_as_string.return_value = "Surah 112:1-4 - Say, He is Allah, the One."
        MockHadith.return_value.run_as_string.return_value = "Sahih Bukhari - The Prophet said..."

        mock_client = MagicMock()
        mock_anthropic.Anthropic.return_value = mock_client
        mock_client.messages.create.return_value = _make_claude_response(json.dumps(VALID_EVAL_RESPONSE))

        ev = DawahEvaluator(mock_settings, mock_db)
        # Store references for test assertions
        ev._mock_client = mock_client
        ev._mock_quran = MockQuran.return_value
        ev._mock_hadith = MockHadith.return_value
        yield ev


# --- resolve_model_points ---


class TestResolveModelPoints:
    def test_uses_persona_override_when_present(self, evaluator):
        """Should use persona's model_points_override for the question."""
        points = evaluator._resolve_model_points(SAMPLE_QUESTION, ATHEIST_PERSONA)
        assert points == [
            "God as the uncaused first cause",
            "The concept of God in Islam is rational and logically coherent",
        ]

    def test_falls_back_to_question_default(self, evaluator):
        """Should use question's model_points when persona has no override."""
        points = evaluator._resolve_model_points(SAMPLE_QUESTION, CHRISTIAN_PERSONA)
        assert points == SAMPLE_QUESTION["model_points"]

    def test_empty_override_map_uses_default(self, evaluator):
        """Persona with empty model_points_override should fall back to question default."""
        persona_no_overrides = {**ATHEIST_PERSONA, "model_points_override": {}}
        points = evaluator._resolve_model_points(SAMPLE_QUESTION, persona_no_overrides)
        assert points == SAMPLE_QUESTION["model_points"]


# --- build_query ---


class TestBuildQuery:
    def test_combines_text_and_keywords(self, evaluator):
        """Query should include question text and topic_keywords."""
        query = evaluator._build_query(SAMPLE_QUESTION)
        assert "Does God exist?" in query
        assert "fitrah" in query
        assert "creation" in query

    def test_no_keywords_uses_text_only(self, evaluator):
        """Question without topic_keywords should use text alone."""
        q = {**SAMPLE_QUESTION, "topic_keywords": []}
        query = evaluator._build_query(q)
        assert query == "Does God exist?"


# --- parse_response ---


class TestParseResponse:
    def test_parses_clean_json(self, evaluator):
        """Should parse a clean JSON response."""
        response = _make_claude_response(json.dumps(VALID_EVAL_RESPONSE))
        result = evaluator._parse_response(response)
        assert result["overall"] == 4.0
        assert result["scores"]["accuracy"] == 4

    def test_parses_markdown_fenced_json(self, evaluator):
        """Should parse JSON wrapped in markdown code fences."""
        fenced = f"```json\n{json.dumps(VALID_EVAL_RESPONSE)}\n```"
        response = _make_claude_response(fenced)
        result = evaluator._parse_response(response)
        assert result["overall"] == 4.0

    def test_retries_on_invalid_json(self, evaluator):
        """Should retry once if Claude returns invalid JSON."""
        bad_response = _make_claude_response("This is not JSON at all")
        # Mock the retry to return valid JSON
        evaluator._mock_client.messages.create.return_value = _make_claude_response(json.dumps(VALID_EVAL_RESPONSE))
        result = evaluator._parse_response(bad_response)
        assert result["overall"] == 4.0
        # Verify retry was called
        evaluator._mock_client.messages.create.assert_called_once()

    def test_raises_on_double_failure(self, evaluator):
        """Should raise ValueError if both initial parse and retry fail."""
        bad_response = _make_claude_response("not json")
        evaluator._mock_client.messages.create.return_value = _make_claude_response("still not json")
        with pytest.raises(ValueError, match="invalid JSON after retry"):
            evaluator._parse_response(bad_response)

    def test_validates_missing_fields(self, evaluator):
        """Should raise ValueError if response JSON is missing required fields."""
        incomplete = {"scores": {"accuracy": 4}, "overall": 4.0}
        response = _make_claude_response(json.dumps(incomplete))
        with pytest.raises(ValueError, match="missing required fields"):
            evaluator._parse_response(response)


# --- get_sources (caching) ---


class TestGetSources:
    def test_cache_miss_calls_kalimat(self, evaluator, mock_db):
        """On cache miss, should call SearchQuran + SearchHadith and store each independently."""
        quran, hadith = evaluator._get_sources("q_test_god_exist", "test query")
        assert "Surah 112" in quran
        assert "Sahih Bukhari" in hadith
        # quran and hadith are cached independently (one $set per source)
        assert mock_db.store_kalimat_cache.call_count == 2

    def test_cache_hit_skips_kalimat(self, evaluator, mock_db):
        """On cache hit, should return cached results without calling Kalimat."""
        mock_db.get_kalimat_cache.return_value = {
            "_id": "q_test_god_exist",
            "quran_text": "cached quran",
            "hadith_text": "cached hadith",
        }
        quran, hadith = evaluator._get_sources("q_test_god_exist", "test query")
        assert quran == "cached quran"
        assert hadith == "cached hadith"
        evaluator._mock_quran.run_as_string.assert_not_called()
        evaluator._mock_hadith.run_as_string.assert_not_called()

    def test_quran_fails_hadith_succeeds(self, evaluator, mock_db):
        """If quran search fails but hadith succeeds, return empty quran + valid hadith,
        and only the successful (hadith) source gets cached so quran can retry next time."""
        evaluator._mock_quran.run_as_string.side_effect = Exception("API timeout")
        quran, hadith = evaluator._get_sources("q_test_god_exist", "test query")
        assert quran == ""
        assert "Sahih Bukhari" in hadith
        mock_db.store_kalimat_cache.assert_called_once()
        # Only hadith_text was written; quran_text must not be cached on failure
        kwargs = mock_db.store_kalimat_cache.call_args.kwargs
        assert "hadith_text" in kwargs
        assert "quran_text" not in kwargs

    def test_both_fail_uses_fallback(self, evaluator, mock_db):
        """On both failures with fallback available, should use fallback text."""
        evaluator._mock_quran.run_as_string.side_effect = Exception("API timeout")
        evaluator._mock_hadith.run_as_string.side_effect = Exception("API timeout")
        quran, hadith = evaluator._get_sources(
            "q_test_suffering", "test query", fallback=QUESTION_WITH_FALLBACK["kalimat_fallback"]
        )
        assert "Surah Al-Baqarah" in quran
        assert hadith == ""

    def test_both_fail_no_fallback_raises(self, evaluator, mock_db):
        """On both failures without fallback, should raise."""
        evaluator._mock_quran.run_as_string.side_effect = Exception("API timeout")
        evaluator._mock_hadith.run_as_string.side_effect = Exception("API timeout")
        with pytest.raises(RuntimeError, match="Both Kalimat searches failed"):
            evaluator._get_sources("q_test_god_exist", "test query")


# --- evaluate (full pipeline) ---


class TestEvaluate:
    def test_returns_all_required_fields(self, evaluator):
        """Full evaluate() should return dict with all required fields."""
        result = evaluator.evaluate(SAMPLE_QUESTION, ATHEIST_PERSONA, SAMPLE_ANSWER)
        assert "scores" in result
        assert "overall" in result
        assert "strengths" in result
        assert "improvements" in result
        assert "model_points_missed" in result
        assert "retrieved_sources_used" in result

    def test_persona_context_in_claude_message(self, evaluator):
        """The user message sent to Claude should include persona context."""
        evaluator.evaluate(SAMPLE_QUESTION, ATHEIST_PERSONA, SAMPLE_ANSWER)
        call_args = evaluator._mock_client.messages.create.call_args
        user_message = call_args.kwargs["messages"][0]["content"]
        assert "Test Curious Atheist" in user_message
        assert "atheist" in user_message
        assert "Penalize appeals to scriptural authority" in user_message

    def test_uses_persona_override_points(self, evaluator):
        """Claude message should contain persona-overridden model_points, not question defaults."""
        evaluator.evaluate(SAMPLE_QUESTION, ATHEIST_PERSONA, SAMPLE_ANSWER)
        call_args = evaluator._mock_client.messages.create.call_args
        user_message = call_args.kwargs["messages"][0]["content"]
        assert "uncaused first cause" in user_message
        # The question default points should NOT be present
        assert "Fitrah - innate disposition" not in user_message

    def test_trainee_answer_in_tags(self, evaluator):
        """Claude message should contain the trainee's answer wrapped in anti-injection tags."""
        evaluator.evaluate(SAMPLE_QUESTION, ATHEIST_PERSONA, SAMPLE_ANSWER)
        call_args = evaluator._mock_client.messages.create.call_args
        user_message = call_args.kwargs["messages"][0]["content"]
        assert SAMPLE_ANSWER in user_message
        assert "<trainee_answer>" in user_message
        assert "</trainee_answer>" in user_message

    def test_retrieved_sources_in_message(self, evaluator):
        """Claude message should contain the Kalimat-retrieved sources."""
        evaluator.evaluate(SAMPLE_QUESTION, ATHEIST_PERSONA, SAMPLE_ANSWER)
        call_args = evaluator._mock_client.messages.create.call_args
        user_message = call_args.kwargs["messages"][0]["content"]
        assert "Surah 112:1-4" in user_message
        assert "Sahih Bukhari" in user_message

    def test_system_prompt_loaded(self, evaluator):
        """Claude call should use the evaluator system prompt."""
        evaluator.evaluate(SAMPLE_QUESTION, ATHEIST_PERSONA, SAMPLE_ANSWER)
        call_args = evaluator._mock_client.messages.create.call_args
        assert "system" in call_args.kwargs
        assert call_args.kwargs["system"] is not None

    def test_temperature_zero(self, evaluator):
        """Claude call should use temperature=0 for deterministic output."""
        evaluator.evaluate(SAMPLE_QUESTION, ATHEIST_PERSONA, SAMPLE_ANSWER)
        call_args = evaluator._mock_client.messages.create.call_args
        assert call_args.kwargs["temperature"] == 0.0

    def test_different_personas_produce_different_messages(self, evaluator):
        """Same question under different personas should produce different user messages."""
        evaluator.evaluate(SAMPLE_QUESTION, ATHEIST_PERSONA, SAMPLE_ANSWER)
        atheist_msg = evaluator._mock_client.messages.create.call_args.kwargs["messages"][0]["content"]

        evaluator.evaluate(SAMPLE_QUESTION, CHRISTIAN_PERSONA, SAMPLE_ANSWER)
        christian_msg = evaluator._mock_client.messages.create.call_args.kwargs["messages"][0]["content"]

        assert atheist_msg != christian_msg
        assert "Curious Atheist" in atheist_msg
        assert "Curious Christian" in christian_msg
        # Atheist uses override points, Christian uses question defaults
        assert "uncaused first cause" in atheist_msg
        assert "Fitrah" in christian_msg
