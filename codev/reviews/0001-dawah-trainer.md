# Review: Dawah Trainer

## Metadata
- **ID**: review-2026-04-19-dawah-trainer
- **Status**: complete (backend phases 1-3); phase 4 (frontend) tracked separately in `ansari-frontend`
- **Specification**: codev/specs/0001-dawah-trainer.md
- **Plan**: codev/plans/0001-dawah-trainer.md
- **Created**: 2026-04-19

## Summary

Backend slice of the Dawah Trainer feature is in place: persona/question seed data, evaluation pipeline (Kalimat retrieval → persona-aware Claude scoring), training API router, XP accumulation, and a Kalimat per-source cache. End-to-end demo path works against a live `ANTHROPIC_API_KEY` and `KALEMAT_API_KEY`. 76 unit tests pass; ruff clean.

The frontend (phase 4) lives in the sibling `ansari-frontend` repo and is not covered by this review.

## Delivered vs. Spec Success Criteria

| Criterion | Status |
|---|---|
| 4 personas seeded | Done — `seed_personas.json` (4 personas, Default workspace) |
| 20+ questions seeded | Done — 28 questions in `seed_questions.json` |
| `model_points_override` per persona | Done — atheist persona overrides several questions; `_resolve_model_points` resolves persona-first then question-default |
| `POST /evaluate` returns structured JSON in <10s | Done — single non-streaming Claude call, temp=0, validated against `REQUIRED_FIELDS` |
| Persona-differentiated feedback | Done — different personas produce different user-messages to Claude (test verified) |
| Existing Ansari endpoints unaffected | Done — new router mounted at `/api/v2/training/*`, no modifications to chat handlers |
| XP accumulated/displayed | Done — `update_user_xp` (atomic `$inc` with upsert), `GET /progress` returns `xp` + `evaluations_count` |
| Kalimat results cached | Done — per-source caching: quran_text and hadith_text cached independently so a transient failure on one source does not poison the other |
| Seed validation | Done — `seed_personas` raises if a `question_id` doesn't resolve |
| Core path TDD | Done — evaluator + router + db tests written test-first; 76 unit tests passing |

## What Changed (Backend)

**New files**
- `src/ansari/routers/training_router.py` — `/personas`, `/personas/{id}/questions`, `/evaluate`, `/progress`, `/health`
- `src/ansari/services/evaluator.py` — `DawahEvaluator` (Kalimat retrieval, prompt assembly, Claude call, JSON parse with one retry)
- `src/ansari/resources/prompts/evaluator_system.txt` — teacher-anchored rubric, anti-injection rules, JSON contract
- `src/ansari/resources/personas/seed_personas.json`, `src/ansari/resources/questions/seed_questions.json`
- `tests/unit/test_evaluator.py`, `test_training_router.py`, `test_training_db.py`

**Modified**
- `src/ansari/ansari_db.py` — added training DB methods (personas, questions, evaluations, user_progress, kalimat_cache)
- `src/ansari/app/main_api.py` — wires the training router into the FastAPI app

## Issues Found and Resolved During Review

1. **Partial Kalimat cache poisoning** — original `store_kalimat_cache` wrote both `quran_text` and `hadith_text` together, so a quran failure cached an empty quran string permanently. Fixed by making each field optional and only `$set`ting the field whose retrieval succeeded; each source can retry on subsequent calls until its own slot is filled. Test `test_quran_fails_hadith_succeeds` extended to assert the failed source is *not* cached.
2. **`_try_parse_json` IndexError** on text starting with ``` ` ``` but with no newline — guarded with a length check; falls through to JSON decode failure → existing retry path.
3. **Stale lint** — removed unused `timezone` import in `test_training_db.py`.
4. **Auth model drift mid-development** — `/evaluate` was switched from required-auth to **optional auth** (guests can evaluate but accumulate no XP); the corresponding test was stale and asserted 401. Replaced with `test_unauthenticated_evaluate_succeeds_without_xp`, which verifies guests get a 200 + `new_xp_total=0` and that no writes hit `evaluations` or `user_progress`.
5. **CORS-looking 500s** — surfaced during demo testing; root causes were (a) placeholder Anthropic key, then (b) credit balance on a different workspace than the API key. Resolved by generating a fresh key in the workspace that holds the credits. Caught and logged via the existing CORS middleware logging — no code change needed.

## Notes / Risks Carried Forward

- **Eager evaluator construction**: `DawahEvaluator` is built at module import time in `main_api.py`. Missing `KALEMAT_API_KEY`/`ANTHROPIC_API_KEY` will crash startup rather than fail per-request. Consistent with how other routers pull settings, but worth noting for CI.
- **No TTL on Kalimat cache**: cache entries persist until manually evicted. Acceptable for hackathon (Quran/Hadith retrieval results are stable per question), but a `cached_at` cleanup job is straightforward to add later.
- **Single-shot evaluation only**: spec deferred multi-turn "Conversation Mode" as post-hackathon. The current pipeline is stateless single-turn.
- **Unauthenticated XP path**: with optional auth, anonymous users can call `/evaluate` freely. This is intentional for the demo (lowering the activation barrier) but adds Anthropic cost exposure. Consider rate-limiting before public launch.
- **Frontend (phase 4)** is in `ansari-frontend`. Not reviewed here. The Dawah Trainer screens consume `/api/v2/training/*` from this backend.

## Test Coverage

- `test_training_db.py` — 33 tests (CRUD round-trips, seed validation, cache get/set, XP atomic increment)
- `test_evaluator.py` — 23 tests (model_points resolution, query building, JSON parse with markdown fences + retry, per-source caching, persona context in user message, double-failure behavior)
- `test_training_router.py` — 20 tests (endpoint contracts, XP clamping, persona/question linkage check, optional-auth guest path, error message scrubbing)

## Lessons

- **Cache write semantics matter for retryability.** Caching both sources together looked simpler; the per-source split is what keeps a Kalimat hiccup from becoming a permanent data hole.
- **CORS errors in the browser are usually the wrong layer.** Three separate "CORS issues" during demo testing were all backend 5xx where the error response went out before the CORS middleware could attach headers. Reading `bash` task logs solved each one in seconds; trying to debug from the browser would have been miserable.
- **Anthropic credits are workspace-scoped.** Adding credits to one workspace doesn't unlock keys from another. Worth documenting for anyone else onboarding to the project.
- **Auth model changed late** without the test being updated — the test wasn't run between the change and the review. Cheap to add a CI gate that runs `pytest tests/unit/` on every push.
