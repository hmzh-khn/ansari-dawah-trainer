"""Multi-turn dawah conversation service.

Streams in-character persona replies via AsyncAnthropic, tracks turn state in memory,
and triggers transcript-based evaluation when the trainee marks the turn final or
the configured turn cap is reached.

Persistence is deferred to TICK-002 — for now, the conversation store lives in-process.
"""

import math
import uuid
from typing import AsyncIterator, Optional

from anthropic import AsyncAnthropic

from ansari.ansari_db import AnsariDB
from ansari.ansari_logger import get_logger
from ansari.config import Settings
from ansari.services.evaluator import DawahEvaluator
from ansari.util.prompt_mgr import PromptMgr

logger = get_logger(__name__)

BASE_XP = 4


class TurnIndexMismatch(Exception):
    """Raised when the client's turn_index doesn't match the server's expected next index."""


class ConversationService:
    def __init__(self, settings: Settings, db: AnsariDB, evaluator: DawahEvaluator):
        self.settings = settings
        self.db = db
        self.evaluator = evaluator
        self.client = AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY.get_secret_value())
        self.model = settings.ANTHROPIC_MODEL
        self.max_turns = settings.TRAINING_MAX_TURNS
        self.prompt_mgr = PromptMgr()
        self._store: dict[str, dict] = {}

    async def start(
        self,
        persona_id: str,
        question_id: str,
        user_id: Optional[str] = None,
    ) -> dict:
        persona = self.db.get_persona_internal(persona_id)
        if not persona:
            raise ValueError("Persona not found")
        if question_id not in persona.get("question_ids", []):
            raise ValueError("Question is not linked to this persona")
        question = self.db.get_question_internal(question_id)
        if not question:
            raise ValueError("Question not found")

        conversation_id = str(uuid.uuid4())
        opening = question["text"]
        self._store[conversation_id] = {
            "persona_id": persona_id,
            "question_id": question_id,
            "user_id": user_id,
            "persona": persona,
            "question": question,
            "turns": [{"role": "persona", "text": opening}],
            "turn_index": 0,
            "finished": False,
        }
        return {
            "conversation_id": conversation_id,
            "opening_message": opening,
            "max_turns": self.max_turns,
            "turn_index": 0,
        }

    async def next_turn(
        self,
        conversation_id: str,
        trainee_text: str,
        turn_index: int,
        final: bool = False,
    ) -> AsyncIterator[dict]:
        if conversation_id not in self._store:
            raise KeyError(f"Conversation {conversation_id} not found")
        state = self._store[conversation_id]
        if state["finished"]:
            raise ValueError("Conversation is finished")
        if turn_index != state["turn_index"]:
            raise TurnIndexMismatch(
                f"Expected turn_index={state['turn_index']}, got {turn_index}"
            )

        state["turns"].append({"role": "trainee", "text": trainee_text})

        # Stream persona reply
        system_prompt = self._build_persona_system_prompt(state)
        messages = self._build_message_history(state)

        reply_chunks: list[str] = []
        async with self.client.messages.stream(
            model=self.model,
            system=system_prompt,
            messages=messages,
            max_tokens=512,
            temperature=0.7,
        ) as stream:
            async for delta in stream.text_stream:
                reply_chunks.append(delta)
                yield {"type": "delta", "text": delta}

        full_reply = "".join(reply_chunks)
        state["turns"].append({"role": "persona", "text": full_reply})
        state["turn_index"] = turn_index + 1

        # Check whether to evaluate
        is_last_turn = state["turn_index"] >= self.max_turns
        if final or is_last_turn:
            state["finished"] = True
            evaluation = self._evaluate_and_persist(state)
            yield {"type": "evaluation", "evaluation": evaluation}
        else:
            yield {"type": "end", "turn_index": state["turn_index"]}

    def _evaluate_and_persist(self, state: dict) -> dict:
        # Build trainee-only transcript (excluding the opening question? include all for context)
        result = self.evaluator.evaluate_transcript(
            state["question"], state["persona"], state["turns"]
        )
        overall = max(0.0, min(5.0, float(result["overall"])))
        xp_earned = math.floor(overall * BASE_XP)
        new_xp_total = 0
        if state["user_id"]:
            self.db.store_evaluation(
                user_id=state["user_id"],
                question_id=state["question_id"],
                persona_id=state["persona_id"],
                result=result,
                xp_earned=xp_earned,
            )
            xp_result = self.db.update_user_xp(state["user_id"], xp_earned)
            new_xp_total = xp_result["xp"]
        return {
            **result,
            "xp_earned": xp_earned,
            "new_xp_total": new_xp_total,
            "persona_id": state["persona_id"],
        }

    def _build_persona_system_prompt(self, state: dict) -> str:
        persona = state["persona"]
        question = state["question"]
        # SOURCES injected from the cache so persona can engage with cited material
        cached = self.db.get_kalimat_cache(question["_id"]) or {}
        quran_text = cached.get("quran_text", "")
        hadith_text = cached.get("hadith_text", "")
        base = self.prompt_mgr.bind("persona_speaker_system").render(
            persona_name=persona["name"],
            persona_background=persona["background"],
            persona_behavior=persona["behavior"],
            question_text=question["text"],
        )
        sources = f"\n\nSOURCES:\n=== Quran ===\n{quran_text}\n\n=== Hadith ===\n{hadith_text}\n"
        return base + sources

    def _build_message_history(self, state: dict) -> list[dict]:
        """Map internal turns to Anthropic messages format. Persona = assistant, trainee = user."""
        messages = []
        for turn in state["turns"]:
            if turn["role"] == "persona":
                messages.append({"role": "assistant", "content": turn["text"]})
            else:
                messages.append({"role": "user", "content": f"<trainee_turn>{turn['text']}</trainee_turn>"})
        # Anthropic requires the first message to be from user. Opening is from persona (assistant)
        # so we need to drop it from the message list (it's already conveyed via system prompt).
        if messages and messages[0]["role"] == "assistant":
            messages = messages[1:]
        return messages
