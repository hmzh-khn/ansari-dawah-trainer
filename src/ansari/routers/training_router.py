"""FastAPI router for Dawah Trainer training endpoints."""

import math

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from ansari.ansari_db import AnsariDB
from ansari.ansari_logger import get_logger
from ansari.services.evaluator import DawahEvaluator

logger = get_logger(__name__)

BASE_XP = 4  # XP multiplier: overall_score (1-5) * BASE_XP yields 4-20 XP per evaluation
MAX_ANSWER_LENGTH = 5000  # Characters — generous for a free-text dawah answer


class EvaluateRequest(BaseModel):
    question_id: str
    persona_id: str
    trainee_answer: str = Field(..., max_length=MAX_ANSWER_LENGTH)

    @field_validator("trainee_answer")
    @classmethod
    def answer_not_empty(cls, v):
        if not v.strip():
            raise ValueError("trainee_answer must not be empty")
        return v


class EvaluateResponse(BaseModel):
    scores: dict
    overall: float
    strengths: list[str]
    improvements: list[str]
    model_points_missed: list[str]
    retrieved_sources_used: list[str]
    xp_earned: int
    new_xp_total: int
    persona_id: str


def create_training_router(db: AnsariDB, evaluator: DawahEvaluator) -> APIRouter:
    """Factory to create the training router with injected dependencies."""
    router = APIRouter(prefix="/api/v2/training", tags=["training"])

    def get_current_user(request: Request) -> dict:
        """Dependency wrapper — delegates to db.validate_token for proper FastAPI DI."""
        return db.validate_token(request)

    def get_optional_user(request: Request) -> Optional[dict]:
        """Optional auth — returns user dict if authenticated, None otherwise."""
        try:
            return db.validate_token(request)
        except Exception:
            return None

    @router.get("/personas")
    async def list_personas():
        """List all personas. No auth required."""
        return db.get_personas()

    @router.get("/personas/{persona_id}/questions")
    async def get_persona_questions(persona_id: str):
        """Get questions for a persona. model_points excluded."""
        persona = db.get_persona(persona_id)
        if not persona:
            raise HTTPException(status_code=404, detail="Persona not found")
        return db.get_questions_for_persona(persona_id)

    @router.post("/evaluate", response_model=EvaluateResponse)
    async def evaluate_answer(req: EvaluateRequest, token_params: Optional[dict] = Depends(get_optional_user)):
        """Submit a trainee's answer for evaluation with persona context. Auth optional."""
        user_id = token_params["user_id"] if token_params else None

        # Fetch persona (internal — includes evaluation_adjustments + model_points_override)
        persona = db.get_persona_internal(req.persona_id)
        if not persona:
            raise HTTPException(status_code=404, detail="Persona not found")

        # Verify question is in this persona's question_ids
        if req.question_id not in persona.get("question_ids", []):
            raise HTTPException(
                status_code=400,
                detail="Question is not linked to this persona",
            )

        # Fetch question (internal — includes model_points)
        question = db.get_question_internal(req.question_id)
        if not question:
            raise HTTPException(status_code=404, detail="Question not found")

        # Evaluate
        try:
            result = evaluator.evaluate(question, persona, req.trainee_answer)
        except Exception as e:
            logger.error(f"Evaluation failed: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail="Evaluation failed")

        # Calculate XP with clamped overall score
        overall = max(0.0, min(5.0, float(result["overall"])))
        xp_earned = math.floor(overall * BASE_XP)

        # Store evaluation and update XP only for authenticated users
        new_xp_total = 0
        if user_id:
            db.store_evaluation(
                user_id=user_id,
                question_id=req.question_id,
                persona_id=req.persona_id,
                result=result,
                xp_earned=xp_earned,
            )
            xp_result = db.update_user_xp(user_id, xp_earned)
            new_xp_total = xp_result["xp"]

        return {
            **result,
            "xp_earned": xp_earned,
            "new_xp_total": new_xp_total,
            "persona_id": req.persona_id,
        }

    @router.get("/progress")
    async def get_progress(token_params: dict = Depends(get_current_user)):
        """Get trainee's current XP and evaluation count."""
        return db.get_user_progress(token_params["user_id"])

    @router.get("/health")
    async def health_check():
        """Simple health check for the training module."""
        return {"status": "ok"}

    return router
