"""Dawah Trainer evaluation pipeline.

Retrieves Islamic texts via Kalimat (SearchQuran + SearchHadith),
then calls Claude to evaluate a trainee's answer with persona-aware context.
"""

import json

import anthropic

from ansari.ansari_db import AnsariDB
from ansari.ansari_logger import get_logger
from ansari.config import Settings
from ansari.tools.search_hadith import SearchHadith
from ansari.tools.search_quran import SearchQuran
from ansari.util.prompt_mgr import PromptMgr

logger = get_logger(__name__)


class DawahEvaluator:
    def __init__(self, settings: Settings, db: AnsariDB):
        self.search_quran = SearchQuran(settings.KALEMAT_API_KEY.get_secret_value())
        self.search_hadith = SearchHadith(settings.KALEMAT_API_KEY.get_secret_value())
        self.client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY.get_secret_value())
        self.prompt_mgr = PromptMgr()
        self.model = settings.ANTHROPIC_MODEL
        self.db = db

    def evaluate(self, question: dict, persona: dict, trainee_answer: str) -> dict:
        """Evaluate a trainee's answer against retrieved sources with persona context.

        Args:
            question: Full question dict (with model_points) from get_question_internal
            persona: Full persona dict (with evaluation_adjustments) from get_persona_internal
            trainee_answer: The trainee's free-text answer

        Returns:
            Structured evaluation dict with scores, strengths, improvements, etc.
        """
        query = self._build_query(question)

        quran_text, hadith_text = self._get_sources(question["_id"], query, fallback=question.get("kalimat_fallback"))

        model_points = self._resolve_model_points(question, persona)

        user_message = self._build_user_message(question, persona, model_points, trainee_answer, quran_text, hadith_text)

        response = self.client.messages.create(
            model=self.model,
            system=self._get_system_prompt(),
            messages=[{"role": "user", "content": user_message}],
            max_tokens=2048,
            temperature=0.0,
        )

        return self._parse_response(response)

    def evaluate_transcript(self, question: dict, persona: dict, transcript: list[dict]) -> dict:
        """Evaluate a multi-turn conversation transcript with persona context.

        Args:
            question: Full question dict (with model_points) from get_question_internal
            persona: Full persona dict (with evaluation_adjustments) from get_persona_internal
            transcript: List of {"role": "trainee"|"persona", "text": str} turns in order

        Returns:
            Structured evaluation dict including final_position_per_model_point and trajectory_notes.
        """
        query = self._build_query(question)
        quran_text, hadith_text = self._get_sources(question["_id"], query, fallback=question.get("kalimat_fallback"))
        model_points = self._resolve_model_points(question, persona)

        user_message = self._build_transcript_user_message(
            question, persona, model_points, transcript, quran_text, hadith_text
        )

        response = self.client.messages.create(
            model=self.model,
            system=self.prompt_mgr.bind("evaluator_transcript_system").render(),
            messages=[{"role": "user", "content": user_message}],
            max_tokens=2048,
            temperature=0.0,
        )

        return self._parse_response(response, required=self.TRANSCRIPT_REQUIRED_FIELDS)

    def _build_transcript_user_message(
        self,
        question: dict,
        persona: dict,
        model_points: list[str],
        transcript: list[dict],
        quran_text: str,
        hadith_text: str,
    ) -> str:
        """Format the user message for transcript-based evaluation."""
        model_points_section = ""
        if model_points:
            points = "\n".join(f"- {p}" for p in model_points)
            model_points_section = f"\nMODEL POINTS (teacher-reviewed key points a good answer should cover):\n{points}\n"

        adjustments_section = ""
        adjustments = persona.get("evaluation_adjustments", [])
        if adjustments:
            adj_text = "\n".join(f"- {a}" for a in adjustments)
            adjustments_section = f"\nEVALUATION ADJUSTMENTS for this persona:\n{adj_text}\n"

        turns_text = "\n".join(
            f"[{turn['role'].upper()}]: {turn['text']}" for turn in transcript
        )

        return f"""QUESTION (asked by persona at start): {question["text"]}
TOPIC: {question["topic"]}

PERSONA: {persona["name"]}
BACKGROUND: {persona["background"]}
BEHAVIOR: {persona["behavior"]}
{adjustments_section}
RETRIEVED_SOURCES (from Kalimat API — ground your evaluation in these):

=== Quran ===
{quran_text}

=== Hadith ===
{hadith_text}
{model_points_section}
CONVERSATION TRANSCRIPT:
<transcript>
{turns_text}
</transcript>

Evaluate the trainee's performance across this entire conversation \
using the rubric, tailored to THIS persona. Return JSON only."""

    def _resolve_model_points(self, question: dict, persona: dict) -> list[str]:
        """Use persona's model_points_override if it has one for this question, else question default."""
        overrides = persona.get("model_points_override", {})
        return overrides.get(question["_id"], question.get("model_points", []))

    def _get_sources(self, question_id: str, query: str, fallback: str | None = None) -> tuple[str, str]:
        """Retrieve Kalimat sources. quran_text and hadith_text are cached independently,
        so a transient failure on one source does not block retrying it later."""
        cached = self.db.get_kalimat_cache(question_id) or {}
        quran_text = cached.get("quran_text")
        hadith_text = cached.get("hadith_text")
        quran_failed = False
        hadith_failed = False

        if quran_text is None:
            try:
                quran_text = self.search_quran.run_as_string(query, num_results=5)
                self.db.store_kalimat_cache(question_id, quran_text=quran_text)
            except Exception as e:
                logger.error(f"Kalimat Quran search failed for {question_id}: {e}")
                quran_text = ""
                quran_failed = True

        if hadith_text is None:
            try:
                hadith_text = self.search_hadith.run_as_string(query, num_results=3)
                self.db.store_kalimat_cache(question_id, hadith_text=hadith_text)
            except Exception as e:
                logger.error(f"Kalimat Hadith search failed for {question_id}: {e}")
                hadith_text = ""
                hadith_failed = True

        if quran_failed and hadith_failed:
            if fallback:
                return fallback, ""
            raise RuntimeError(f"Both Kalimat searches failed for {question_id}")

        return quran_text, hadith_text

    def _build_query(self, question: dict) -> str:
        """Combine question text with topic_keywords for better retrieval."""
        keywords = question.get("topic_keywords", [])
        if keywords:
            return f"{question['text']} {' '.join(keywords)}"
        return question["text"]

    def _build_user_message(
        self,
        question: dict,
        persona: dict,
        model_points: list[str],
        answer: str,
        quran_text: str,
        hadith_text: str,
    ) -> str:
        """Format the user message with persona context, sources, model_points, and trainee answer."""
        model_points_section = ""
        if model_points:
            points = "\n".join(f"- {p}" for p in model_points)
            model_points_section = f"\nMODEL POINTS (teacher-reviewed key points a good answer should cover):\n{points}\n"

        adjustments_section = ""
        adjustments = persona.get("evaluation_adjustments", [])
        if adjustments:
            adj_text = "\n".join(f"- {a}" for a in adjustments)
            adjustments_section = f"\nEVALUATION ADJUSTMENTS for this persona:\n{adj_text}\n"

        return f"""QUESTION: {question["text"]}
TOPIC: {question["topic"]}

PERSONA: {persona["name"]}
BACKGROUND: {persona["background"]}
BEHAVIOR: {persona["behavior"]}
{adjustments_section}
RETRIEVED_SOURCES (from Kalimat API — ground your evaluation in these):

=== Quran ===
{quran_text}

=== Hadith ===
{hadith_text}
{model_points_section}
TRAINEE'S ANSWER:
<trainee_answer>
{answer}
</trainee_answer>

Evaluate the answer using the rubric, tailored to THIS persona. Return JSON only."""

    def _get_system_prompt(self) -> str:
        """Load the evaluator system prompt from the prompts directory."""
        return self.prompt_mgr.bind("evaluator_system").render()

    REQUIRED_FIELDS = {"scores", "overall", "strengths", "improvements", "model_points_missed", "retrieved_sources_used"}
    TRANSCRIPT_REQUIRED_FIELDS = REQUIRED_FIELDS | {"final_position_per_model_point", "trajectory_notes"}

    def _parse_response(self, response, required: set | None = None) -> dict:
        """Parse Claude's JSON response with one retry on failure."""
        text = response.content[0].text.strip()
        parsed = self._try_parse_json(text)
        if parsed is None:
            logger.warning(f"Claude returned invalid JSON, retrying. Raw: {text[:200]}")
            retry = self.client.messages.create(
                model=self.model,
                system="Return ONLY valid JSON. No prose, no markdown fences.",
                messages=[{"role": "user", "content": f"Fix this into valid JSON:\n{text}"}],
                max_tokens=2048,
                temperature=0.0,
            )
            retry_text = retry.content[0].text.strip()
            parsed = self._try_parse_json(retry_text)
            if parsed is None:
                raise ValueError(f"Claude returned invalid JSON after retry. Raw: {retry_text[:200]}")

        self._validate_response(parsed, required=required or self.REQUIRED_FIELDS)
        return parsed

    def _try_parse_json(self, text: str) -> dict | None:
        """Attempt to parse JSON, stripping markdown fences if present. Returns None on failure."""
        text = text.strip()
        if text.startswith("```"):
            parts = text.split("\n", 1)
            if len(parts) == 2:
                text = parts[1].rsplit("```", 1)[0].strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None

    def _validate_response(self, parsed: dict, required: set | None = None) -> None:
        """Validate that the parsed response contains all required fields."""
        required = required or self.REQUIRED_FIELDS
        missing = required - set(parsed.keys())
        if missing:
            raise ValueError(f"Evaluation response missing required fields: {missing}")
