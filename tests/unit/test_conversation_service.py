"""TDD tests for ConversationService — multi-turn persona dialogue with streaming."""

from unittest.mock import MagicMock

import pytest

from ansari.services.conversation_service import ConversationService, TurnIndexMismatch


# --- Fixtures ---


SAMPLE_PERSONA = {
    "_id": "persona_atheist",
    "name": "Curious Atheist",
    "background": "atheist",
    "behavior": "Curious but skeptical.",
    "evaluation_adjustments": ["Penalize scripture-first arguments"],
    "question_ids": ["q_god_exist"],
    "model_points_override": {},
}

SAMPLE_QUESTION = {
    "_id": "q_god_exist",
    "text": "Does God exist?",
    "topic": "existence_of_god",
    "tags": ["theology"],
    "topic_keywords": ["existence of God", "fitrah"],
    "model_points": ["Fitrah", "Argument from design"],
}


@pytest.fixture
def mock_settings():
    s = MagicMock()
    s.ANTHROPIC_API_KEY.get_secret_value.return_value = "test-key"
    s.ANTHROPIC_MODEL = "claude-sonnet-4-5"
    s.TRAINING_MAX_TURNS = 3
    return s


@pytest.fixture
def mock_db():
    db = MagicMock()
    db.get_persona_internal.return_value = SAMPLE_PERSONA
    db.get_question_internal.return_value = SAMPLE_QUESTION
    db.get_kalimat_cache.return_value = {"quran_text": "Surah 112:1-4", "hadith_text": "hadith"}
    db.store_evaluation.return_value = "eval_123"
    db.update_user_xp.return_value = {"xp": 16}
    return db


@pytest.fixture
def mock_evaluator():
    ev = MagicMock()
    ev.evaluate_transcript.return_value = {
        "scores": {"accuracy": 4, "citation": 3, "clarity": 4, "tone": 5},
        "overall": 4.0,
        "strengths": ["Good empathy"],
        "improvements": ["Cite more"],
        "model_points_missed": [],
        "final_position_per_model_point": {"Fitrah": "landed"},
        "trajectory_notes": "Improved under pushback.",
        "retrieved_sources_used": ["Surah 112:1-4"],
    }
    return ev


@pytest.fixture
def service(mock_settings, mock_db, mock_evaluator, monkeypatch):
    mock_client = MagicMock()
    monkeypatch.setattr(
        "ansari.services.conversation_service.AsyncAnthropic",
        lambda api_key: mock_client,
    )
    svc = ConversationService(mock_settings, mock_db, mock_evaluator)
    svc.client = mock_client
    return svc


# --- Helpers ---


def make_stream(deltas):
    """Build an async context manager that yields text deltas from Anthropic."""

    class FakeStream:
        def __init__(self, chunks):
            self._chunks = chunks

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        @property
        def text_stream(self):
            async def gen():
                for c in self._chunks:
                    yield c

            return gen()

    return FakeStream(deltas)


# --- Tests ---


class TestStart:
    @pytest.mark.asyncio
    async def test_creates_conversation_with_opening(self, service, mock_db):
        result = await service.start("persona_atheist", "q_god_exist", user_id="u1")
        assert "conversation_id" in result
        assert result["opening_message"] == SAMPLE_QUESTION["text"]
        assert result["max_turns"] == 3
        assert result["turn_index"] == 0

    @pytest.mark.asyncio
    async def test_persona_not_found(self, service, mock_db):
        mock_db.get_persona_internal.return_value = None
        with pytest.raises(ValueError, match="Persona"):
            await service.start("nope", "q_god_exist")

    @pytest.mark.asyncio
    async def test_question_not_in_persona(self, service, mock_db):
        mock_db.get_persona_internal.return_value = {**SAMPLE_PERSONA, "question_ids": ["other"]}
        with pytest.raises(ValueError, match="not linked"):
            await service.start("persona_atheist", "q_god_exist")

    @pytest.mark.asyncio
    async def test_question_not_found(self, service, mock_db):
        mock_db.get_question_internal.return_value = None
        with pytest.raises(ValueError, match="Question"):
            await service.start("persona_atheist", "q_god_exist")


class TestNextTurn:
    @pytest.mark.asyncio
    async def test_streams_persona_reply(self, service):
        started = await service.start("persona_atheist", "q_god_exist", user_id="u1")
        cid = started["conversation_id"]

        service.client.messages.stream = MagicMock(return_value=make_stream(["Hel", "lo"]))

        chunks = []
        async for event in service.next_turn(cid, "Because of fitrah.", turn_index=0):
            chunks.append(event)

        # Should yield message deltas then an end event
        deltas = [c for c in chunks if c["type"] == "delta"]
        assert "".join(d["text"] for d in deltas) == "Hello"
        assert any(c["type"] == "end" for c in chunks)

    @pytest.mark.asyncio
    async def test_turn_index_mismatch_raises(self, service):
        started = await service.start("persona_atheist", "q_god_exist")
        cid = started["conversation_id"]
        service.client.messages.stream = MagicMock(return_value=make_stream(["x"]))

        with pytest.raises(TurnIndexMismatch):
            async for _ in service.next_turn(cid, "hi", turn_index=5):
                pass

    @pytest.mark.asyncio
    async def test_auto_evaluates_on_max_turns(self, service, mock_evaluator):
        started = await service.start("persona_atheist", "q_god_exist", user_id="u1")
        cid = started["conversation_id"]
        service.client.messages.stream = MagicMock(return_value=make_stream(["reply"]))

        # Exhaust all 3 turns
        for i in range(3):
            service.client.messages.stream = MagicMock(return_value=make_stream(["reply"]))
            events = []
            async for e in service.next_turn(cid, f"trainee turn {i}", turn_index=i):
                events.append(e)

        # Last turn should have triggered evaluation
        assert mock_evaluator.evaluate_transcript.called
        eval_events = [e for e in events if e["type"] == "evaluation"]
        assert len(eval_events) == 1
        assert eval_events[0]["evaluation"]["overall"] == 4.0

    @pytest.mark.asyncio
    async def test_final_flag_triggers_evaluation_early(self, service, mock_evaluator):
        started = await service.start("persona_atheist", "q_god_exist", user_id="u1")
        cid = started["conversation_id"]
        service.client.messages.stream = MagicMock(return_value=make_stream(["reply"]))

        events = []
        async for e in service.next_turn(cid, "final answer", turn_index=0, final=True):
            events.append(e)

        assert mock_evaluator.evaluate_transcript.called
        assert any(e["type"] == "evaluation" for e in events)

    @pytest.mark.asyncio
    async def test_unknown_conversation_raises(self, service):
        with pytest.raises(KeyError):
            async for _ in service.next_turn("nope", "hi", turn_index=0):
                pass

    @pytest.mark.asyncio
    async def test_cannot_continue_finished_conversation(self, service):
        started = await service.start("persona_atheist", "q_god_exist", user_id="u1")
        cid = started["conversation_id"]
        service.client.messages.stream = MagicMock(return_value=make_stream(["reply"]))

        async for _ in service.next_turn(cid, "answer", turn_index=0, final=True):
            pass

        service.client.messages.stream = MagicMock(return_value=make_stream(["reply2"]))
        with pytest.raises(ValueError, match="finished"):
            async for _ in service.next_turn(cid, "more", turn_index=1):
                pass

    @pytest.mark.asyncio
    async def test_authenticated_xp_is_persisted(self, service, mock_db):
        started = await service.start("persona_atheist", "q_god_exist", user_id="u1")
        cid = started["conversation_id"]
        service.client.messages.stream = MagicMock(return_value=make_stream(["reply"]))

        async for _ in service.next_turn(cid, "answer", turn_index=0, final=True):
            pass

        mock_db.store_evaluation.assert_called_once()
        mock_db.update_user_xp.assert_called_once()

    @pytest.mark.asyncio
    async def test_guest_does_not_persist_xp(self, service, mock_db):
        started = await service.start("persona_atheist", "q_god_exist", user_id=None)
        cid = started["conversation_id"]
        service.client.messages.stream = MagicMock(return_value=make_stream(["reply"]))

        async for _ in service.next_turn(cid, "answer", turn_index=0, final=True):
            pass

        mock_db.store_evaluation.assert_not_called()
        mock_db.update_user_xp.assert_not_called()
