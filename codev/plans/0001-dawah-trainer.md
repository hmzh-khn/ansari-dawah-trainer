# Plan: Dawah Trainer

## Metadata
- **ID**: plan-2026-04-18-dawah-trainer
- **Status**: draft
- **Specification**: codev/specs/0001-dawah-trainer.md
- **Created**: 2026-04-18

## Executive Summary
Build the Dawah Trainer as a parallel module within the existing Ansari backend (Approach 1 from the spec). The evaluation pipeline calls `SearchQuran` and `SearchHadith` directly as library functions, then makes a single non-streaming Claude API call for structured JSON feedback. No changes to existing Ansari chat functionality.

All backend code is developed **test-first (TDD)**: write the failing test, then write the implementation to make it pass.

5 phases: seed data, evaluation pipeline, API router + XP/leveling, frontend training UI, i18n.

## Success Metrics
- [ ] 10-15 questions seeded in MongoDB with topic/difficulty/keywords
- [ ] `POST /evaluate` returns structured JSON in < 10s
- [ ] 3 demo scenarios produce accurate, grounded feedback
- [ ] Existing Ansari endpoints unaffected
- [ ] All 4 leveling tiers functional with XP tracking and question gating
- [ ] Kalimat results cached per question_id
- [ ] i18n-ready: UI uses translation keys, RTL supported
- [ ] All backend features developed TDD -- tests written before implementation, all passing

## Phases (Machine Readable)

```json
{
  "phases": [
    {"id": "phase_1", "title": "Question Bank & Data Layer"},
    {"id": "phase_2", "title": "Evaluation Pipeline & Caching"},
    {"id": "phase_3", "title": "API Router, XP & Leveling"},
    {"id": "phase_4", "title": "Frontend Training UI"},
    {"id": "phase_5", "title": "i18n Integration"}
  ]
}
```

## Phase Breakdown

### Phase 1: Question Bank & Data Layer
**Dependencies**: None

#### Objectives
- Establish the question data model and seed the database
- Add DB methods for question CRUD, evaluation storage, and user progress
- **TDD**: Write tests for all DB methods before implementing them

#### Deliverables
- [ ] `tests/unit/test_training_db.py` -- tests for all DB methods (written FIRST)
- [ ] `src/ansari/resources/questions/seed_questions.json` -- 10-15 curated questions
- [ ] DB methods in `src/ansari/ansari_db.py` for questions, evaluations, and progress
- [ ] Seed script or startup hook to load questions into MongoDB

#### Implementation Details

**TDD sequence**:
1. Write `tests/unit/test_training_db.py` with tests for: `seed_questions`, `get_questions`, `get_question`, `store_evaluation`, `get_user_progress`, `update_user_xp`
2. Run tests -- all fail (red)
3. Implement DB methods -- tests pass (green)
4. Refactor if needed

**New file: `src/ansari/resources/questions/seed_questions.json`**

Array of question objects following the MongoDB document schema from the spec. 3-5 questions per difficulty level across 4-5 topics. All seeded questions are hand-curated and treated as approved (no `reviewed` flag for now).

Example entry:
```json
{
  "_id": "q001",
  "text": "Why do you believe God exists?",
  "topic": "existence_of_god",
  "difficulty": 1,
  "tags": ["theology", "basics", "tabling-common"],
  "topic_keywords": ["existence of God", "fitrah", "creation", "design"],
  "kalimat_fallback": null,
  "model_points": [
    "Fitrah - innate disposition toward recognizing God",
    "Argument from design - complexity of creation points to a Creator",
    "Quran's challenge to produce something similar"
  ],
  "source": "common tabling question"
}
```

**Modified file: `src/ansari/ansari_db.py`**

Add these methods to the `AnsariDB` class:
- `seed_questions(json_path: str)` -- upsert from JSON into `questions` collection (idempotent, keyed on `_id`)
- `get_questions(topic: str = None, difficulty: int = None, max_difficulty: int = None) -> list[dict]` -- query with optional filters. `max_difficulty` supports level gating (Beginner only sees difficulty 1, etc.)
- `get_question(question_id: str) -> dict | None` -- single question by ID
- `store_evaluation(user_id: str, question_id: str, result: dict) -> str` -- save to `evaluations` collection, return evaluation ID
- `get_user_progress(user_id: str) -> dict` -- returns `{xp, level, evaluations_count}`. Aggregates from `evaluations` collection.
- `update_user_xp(user_id: str, xp_delta: int) -> dict` -- increment XP in `user_progress` collection, recalculate level, return updated progress

New MongoDB collections:
- `questions` -- the question bank
- `evaluations` -- each evaluation result with user_id, question_id, scores, xp_earned, timestamp
- `user_progress` -- per-user XP and level: `{_id: user_id, xp: int, level: str}`
- `kalimat_cache` -- cached Kalimat results per question_id (see Phase 2)

#### Acceptance Criteria
- [ ] All tests in `test_training_db.py` pass
- [ ] `seed_questions()` loads all questions from JSON into MongoDB
- [ ] `get_questions(max_difficulty=1)` returns only easy questions
- [ ] `get_question("q001")` returns the correct question
- [ ] Running seed twice does not create duplicates (upsert behavior)
- [ ] `get_user_progress()` returns correct XP and level for a user with evaluation history

#### Test Plan
- **Unit Tests** (TDD): `test_training_db.py` -- test each DB method with a test MongoDB instance
- **Manual Testing**: Run seed script, verify questions in MongoDB via `mongosh`

#### Rollback Strategy
Drop the `questions`, `evaluations`, `user_progress`, and `kalimat_cache` collections. No existing collections are modified.

---

### Phase 2: Evaluation Pipeline & Caching
**Dependencies**: Phase 1

#### Objectives
- Build the core evaluation service that retrieves Islamic texts and gets Claude to evaluate trainee answers
- Create the evaluator system prompt
- Cache Kalimat results per question_id to avoid repeated API calls
- **TDD**: Write tests for the evaluator before implementing it

#### Deliverables
- [ ] `tests/unit/test_evaluator.py` -- tests for evaluator (written FIRST)
- [ ] `src/ansari/resources/prompts/evaluator_system.txt` -- evaluation system prompt
- [ ] `src/ansari/services/evaluator.py` -- evaluation pipeline service with caching

#### Implementation Details

**TDD sequence**:
1. Write `tests/unit/test_evaluator.py` with mocked Kalimat + Claude responses
2. Test: `evaluate()` returns valid JSON with all required fields
3. Test: `_build_query()` combines question text with topic_keywords
4. Test: `_parse_response()` handles valid JSON, markdown-fenced JSON, and invalid JSON
5. Test: cached Kalimat results are used on second call for same question
6. Run tests -- all fail (red)
7. Implement evaluator -- tests pass (green)

**New file: `src/ansari/resources/prompts/evaluator_system.txt`**

```
You are an expert dawah trainer evaluating a trainee da'ee's response to a
question asked at a dawah table. Your role is to give honest, constructive
feedback that helps the trainee improve.

GROUNDING RULE: Base your evaluation ONLY on the Islamic texts provided below
in [RETRIEVED_SOURCES]. Do not introduce hadith, ayat, or scholarly opinions
not present in those sources. If the trainee cites something you cannot verify
from the retrieved sources, flag it as 'unverifiable — advise trainee to
confirm with a scholar.'

TEACHER CONTEXT: The model_points listed below were written and reviewed by
qualified teachers. Use them as the reference for what a good answer should
cover. Your job is to compare the trainee's answer against these teacher-defined
points and the retrieved sources — not to generate independent Islamic guidance.

RUBRIC (score each 1–5):
- Accuracy: Does the answer correctly represent what the retrieved sources say?
- Citation: Did the trainee reference Quran or hadith, even paraphrased?
- Clarity: Is the explanation clear to a non-Muslim unfamiliar with Islam?
- Tone: Is the response warm, respectful, and inviting — not defensive?

LANGUAGE: Respond in the same language as the trainee's answer.

Respond ONLY in this JSON format, no prose outside the JSON:
{
  "scores": {"accuracy": N, "citation": N, "clarity": N, "tone": N},
  "overall": N,
  "strengths": ["...", "..."],
  "improvements": ["...", "..."],
  "model_points_missed": ["key point the trainee missed", "..."],
  "retrieved_sources_used": ["Surah X:Y", "Sahih Bukhari N", ...]
}
```

**New file: `src/ansari/services/evaluator.py`**

```python
class DawahEvaluator:
    def __init__(self, settings: Settings, db: AnsariDB):
        self.search_quran = SearchQuran(settings.KALEMAT_API_KEY.get_secret_value())
        self.search_hadith = SearchHadith(settings.KALEMAT_API_KEY.get_secret_value())
        self.client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY.get_secret_value())
        self.prompt_mgr = PromptMgr()
        self.model = settings.ANTHROPIC_MODEL
        self.db = db  # for Kalimat cache

    def evaluate(self, question: dict, trainee_answer: str) -> dict:
        # Step 1: Build search query
        query = self._build_query(question)

        # Step 2: Retrieve sources (with caching)
        quran_text, hadith_text = self._get_sources(question["_id"], query)

        # Step 3: Build user message
        user_message = self._build_user_message(question, trainee_answer, quran_text, hadith_text)

        # Step 4: Call Claude (non-streaming, structured output)
        response = self.client.messages.create(
            model=self.model,
            system=self._get_system_prompt(),
            messages=[{"role": "user", "content": user_message}],
            max_tokens=2048,
            temperature=0.0
        )

        # Step 5: Parse JSON response
        return self._parse_response(response)

    def _get_sources(self, question_id: str, query: str) -> tuple[str, str]:
        """Retrieve Kalimat sources, using cache if available."""
        cached = self.db.get_kalimat_cache(question_id)
        if cached:
            return cached["quran_text"], cached["hadith_text"]

        quran_text = self.search_quran.run_as_string(query, num_results=5)
        hadith_text = self.search_hadith.run_as_string(query, num_results=5)

        self.db.store_kalimat_cache(question_id, quran_text, hadith_text)
        return quran_text, hadith_text

    def _build_query(self, question: dict) -> str:
        """Combine question text with topic_keywords for better retrieval."""
        keywords = question.get("topic_keywords", [])
        if keywords:
            return f"{question['text']} {' '.join(keywords)}"
        return question["text"]

    def _build_user_message(self, question, answer, quran_text, hadith_text) -> str:
        """Format the user message template."""
        model_points_section = ""
        if question.get("model_points"):
            points = "\n".join(f"- {p}" for p in question["model_points"])
            model_points_section = f"\nMODEL POINTS (teacher-reviewed key points a good answer should cover):\n{points}\n"

        return f"""QUESTION: {question["text"]}
DIFFICULTY: {["easy", "medium", "hard"][question["difficulty"] - 1]}
TOPIC: {question["topic"]}

RETRIEVED_SOURCES (from Kalimat API — ground your evaluation in these):

=== Quran ===
{quran_text}

=== Hadith ===
{hadith_text}
{model_points_section}
TRAINEE'S ANSWER:
{answer}

Evaluate the answer using the rubric. Return JSON only."""

    def _get_system_prompt(self) -> str:
        return self.prompt_mgr.bind("evaluator_system").render()

    def _parse_response(self, response) -> dict:
        """Parse Claude's JSON response. Retry-safe."""
        import json
        text = response.content[0].text.strip()
        # Strip markdown code fences if present
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
        return json.loads(text)
```

Key reused code:
- `SearchQuran` at `src/ansari/tools/search_quran.py:11` -- `run_as_string()` at line 168
- `SearchHadith` at `src/ansari/tools/search_hadith.py:14` -- `run_as_string()` at line 143
- `PromptMgr` at `src/ansari/util/prompt_mgr.py` -- loads prompts from resources/prompts/
- `Settings` at `src/ansari/config.py` -- provides API keys via `.get_secret_value()`

#### Acceptance Criteria
- [ ] All tests in `test_evaluator.py` pass
- [ ] `DawahEvaluator.evaluate()` returns valid JSON with all required fields
- [ ] Retrieved sources come from Kalimat (not invented by Claude)
- [ ] System prompt enforces grounding rule and teacher-in-the-loop framing
- [ ] Second evaluation of same question uses cached Kalimat results
- [ ] Invalid JSON from Claude is handled gracefully
- [ ] Feedback language matches trainee's answer language

#### Test Plan
- **Unit Tests** (TDD): `test_evaluator.py` -- mock Kalimat + Claude, verify pipeline output structure, caching, error handling
- **Integration Test**: Call evaluate with a real question + answer, verify scores are reasonable
- **Manual Testing**: Run evaluator from CLI with the 3 demo questions

#### Risks
- **Risk**: Claude returns prose instead of JSON
  - **Mitigation**: `temperature=0`, explicit "Return JSON only" instruction, parse with fallback retry

---

### Phase 3: API Router, XP & Leveling
**Dependencies**: Phase 1, Phase 2

#### Objectives
- Expose the training functionality via REST endpoints
- Implement XP calculation and level gating
- Wire into the existing FastAPI app
- **TDD**: Write endpoint tests before implementing routes

#### Deliverables
- [ ] `tests/unit/test_training_router.py` -- tests for all endpoints (written FIRST)
- [ ] `src/ansari/routers/training_router.py` -- 4 endpoints
- [ ] 1-line modification to `src/ansari/app/main_api.py`

#### Implementation Details

**TDD sequence**:
1. Write `tests/unit/test_training_router.py` using FastAPI TestClient with mocked DB and evaluator
2. Test: GET /questions returns filtered list, respects level gating
3. Test: GET /questions/{id} returns question or 404
4. Test: POST /evaluate returns structured JSON, awards XP, updates level
5. Test: GET /progress returns current XP and level
6. Test: auth required on /evaluate and /progress
7. Run tests -- all fail (red)
8. Implement router -- tests pass (green)

**New file: `src/ansari/routers/training_router.py`**

```python
router = APIRouter(prefix="/api/v2/training", tags=["training"])

# Leveling constants
LEVELS = [
    {"name": "Beginner",     "min_xp": 0,   "max_difficulty": 1},
    {"name": "Intermediate", "min_xp": 100, "max_difficulty": 2},
    {"name": "Advanced",     "min_xp": 300, "max_difficulty": 3},
    {"name": "Expert",       "min_xp": 700, "max_difficulty": 3},
]

XP_MULTIPLIERS = {"Beginner": 1.0, "Intermediate": 1.5, "Advanced": 2.0, "Expert": 2.5}

class EvaluateRequest(BaseModel):
    question_id: str
    trainee_answer: str

class EvaluateResponse(BaseModel):
    scores: dict
    overall: float
    strengths: list[str]
    improvements: list[str]
    model_points_missed: list[str]
    retrieved_sources_used: list[str]
    xp_earned: int
    new_xp_total: int
    level: str

@router.get("/questions")
async def list_questions(topic: str = None, difficulty: int = None, user=Depends(validate_token)):
    """List questions available to the trainee based on their level."""
    # Get user's level -> determine max_difficulty -> filter questions

@router.get("/questions/{question_id}")
async def get_question(question_id: str):
    """Get a single question by ID."""

@router.post("/evaluate", response_model=EvaluateResponse)
async def evaluate_answer(request: EvaluateRequest, user=Depends(validate_token)):
    """Submit a trainee's answer for evaluation."""
    # 1. Fetch question from DB
    # 2. Verify question exists
    # 3. Verify trainee's level allows this difficulty
    # 4. Call DawahEvaluator.evaluate()
    # 5. Calculate XP earned: overall_score * XP_MULTIPLIERS[level]
    # 6. Store evaluation, update XP
    # 7. Return result with updated progress

@router.get("/progress")
async def get_progress(user=Depends(validate_token)):
    """Get trainee's current XP, level, and evaluation history."""
```

**Modified file: `src/ansari/app/main_api.py`**

Add after existing router includes:
```python
from ansari.routers.training_router import router as training_router
app.include_router(training_router)
```

#### Acceptance Criteria
- [ ] All tests in `test_training_router.py` pass
- [ ] `GET /api/v2/training/questions` returns questions filtered by user's level
- [ ] `GET /api/v2/training/questions/q001` returns single question (model_points excluded from response)
- [ ] `POST /api/v2/training/evaluate` returns structured evaluation with XP earned
- [ ] XP is correctly calculated using level multiplier
- [ ] User level updates when XP crosses threshold
- [ ] `GET /api/v2/training/progress` returns current XP, level, evaluation count
- [ ] Auth required on `/evaluate` and `/progress` endpoints
- [ ] Trainee cannot evaluate a question above their level -> 403
- [ ] Invalid question_id returns 404

#### Test Plan
- **Unit Tests** (TDD): `test_training_router.py` -- TestClient with mocked dependencies
- **Integration Tests**: Full request cycle with test database
- **Manual Testing**: curl commands against running server

---

### Phase 4: Frontend Training UI
**Dependencies**: Phase 3

#### Objectives
- Build the practice interface for trainees
- Display questions (gated by level), accept answers, show feedback
- Show XP progress bar and level indicator

#### Deliverables
- [ ] `src/services/TrainingService.ts` -- API client
- [ ] `src/types/trainingTypes.ts` -- TypeScript interfaces
- [ ] `src/store/slices/trainingSlice.ts` -- Redux state (includes progress/XP)
- [ ] `src/app/(app)/training/index.tsx` -- Question browser (level-gated)
- [ ] `src/app/(app)/training/[questionId].tsx` -- Practice screen
- [ ] `src/app/(app)/training/results.tsx` -- Feedback display with XP earned
- [ ] `src/app/(app)/training/_layout.tsx` -- Layout wrapper
- [ ] Modified: `src/store/store.ts` -- add training reducer
- [ ] Modified: `src/components/menu/SideMenuBody.tsx` -- add Practice nav item

#### Implementation Details

**`src/services/TrainingService.ts`** -- follows `ChatService.ts` pattern:
- Uses `ApiService.fetchWithAuthRetry()` for authenticated requests
- `getQuestions(topic?, difficulty?)` -- GET /api/v2/training/questions
- `getQuestion(id)` -- GET /api/v2/training/questions/{id}
- `submitAnswer(questionId, answer)` -- POST /api/v2/training/evaluate
- `getProgress()` -- GET /api/v2/training/progress
- Returns parsed JSON (not streaming)

**`src/types/trainingTypes.ts`**:
```typescript
interface Question {
  id: string
  text: string
  topic: string
  difficulty: number
  tags: string[]
}

interface EvaluationResult {
  scores: { accuracy: number; citation: number; clarity: number; tone: number }
  overall: number
  strengths: string[]
  improvements: string[]
  model_points_missed: string[]
  retrieved_sources_used: string[]
  xp_earned: number
  new_xp_total: number
  level: string
}

interface UserProgress {
  xp: number
  level: string
  evaluations_count: number
}
```

**`src/store/slices/trainingSlice.ts`** -- manages:
- `questions: Question[]`
- `activeQuestion: Question | null`
- `evaluationResult: EvaluationResult | null`
- `isEvaluating: boolean`
- `progress: UserProgress` (XP, level, count)
- `filters: { topic: string | null, difficulty: number | null }`

**`src/app/(app)/training/index.tsx`** -- Question browser:
- XP progress bar at top (current XP / next level threshold, level label)
- Flat list of question cards
- Each card: question text (truncated), topic badge, difficulty dots (1-3)
- Questions above user's level shown as locked (grayed out, lock icon)
- Tap unlocked question navigates to `/training/[questionId]`
- Uses existing theme colors and NativeWind classes

**`src/app/(app)/training/[questionId].tsx`** -- Practice screen:
- Full question text in a styled card
- Topic badge and difficulty indicator
- Multiline TextInput for answer (reference `ChatInput.tsx` for RTL support, dynamic height)
- Submit button -> calls `TrainingService.submitAnswer()`
- Loading spinner while evaluating (non-streaming, expect 5-10s)
- On success, navigates to results with evaluation data

**`src/app/(app)/training/results.tsx`** -- Results screen:
- XP earned banner at top (e.g., "+12 XP")
- 4 score displays (accuracy, citation, clarity, tone) -- number + label + color scale
- Strengths section (green-tinted cards)
- Improvements section (yellow-tinted cards)
- Model points missed section
- Retrieved sources section (expandable list of ayahs/hadith)
- "Try Again" button -> navigates back to same question
- "Next Question" button -> navigates to question browser
- Level-up animation if user crossed a threshold

#### Acceptance Criteria
- [ ] User can browse questions from the question list
- [ ] Questions above user's level appear locked
- [ ] User can type an answer and submit
- [ ] Loading state shows while evaluation runs
- [ ] Scores, feedback, and retrieved sources display correctly
- [ ] XP earned and updated total shown on results screen
- [ ] "Try Again" and "Next Question" navigation works
- [ ] "Practice" appears in the side menu
- [ ] XP progress bar reflects current state

#### Test Plan
- **Manual Testing**: Full flow -- open app, tap Practice, select question, type answer, submit, view results, verify XP updates
- **Edge Cases**: Empty answer submission, slow network, back navigation during evaluation, level-up mid-session

---

### Phase 5: i18n Integration
**Dependencies**: Phase 4

#### Objectives
- Ensure all training UI strings use the existing i18n translation system
- Support RTL layout for Arabic users
- Claude evaluation feedback already responds in trainee's language (handled by system prompt)

#### Deliverables
- [ ] Translation keys added to existing i18n files for all training UI strings
- [ ] RTL layout tested on training screens
- [ ] Question schema supports future multi-language fields (document in code comments)

#### Implementation Details

The existing Ansari frontend uses an i18n system with translation keys. All hardcoded strings in the training UI (Phase 4) need to be converted to translation keys:
- Screen titles: "Practice", "Results", "Question Browser"
- Button labels: "Submit Answer", "Try Again", "Next Question"
- Status text: "Evaluating...", "XP Earned", level names
- Topic category labels
- Difficulty labels: "Easy", "Medium", "Hard"
- Score dimension labels: "Accuracy", "Citation", "Clarity", "Tone"

RTL considerations:
- Score layouts should flip correctly
- Question text and answer input should respect text direction
- Navigation and icons should mirror

Future multi-language support (documented, not implemented):
- Question documents could add `text_ar`, `text_ur` fields
- model_points could have language variants
- Topic/tag labels could be localized

#### Acceptance Criteria
- [ ] No hardcoded English strings in training UI components
- [ ] All training strings have entries in translation files
- [ ] RTL layout renders correctly on all training screens
- [ ] Claude feedback is returned in the language of the trainee's answer

#### Test Plan
- **Manual Testing**: Switch app language, verify all training strings translate. Test with Arabic to verify RTL layout.

---

## Dependency Map
```
Phase 1 (Data) ──→ Phase 2 (Evaluator) ──→ Phase 3 (API + XP) ──→ Phase 4 (Frontend) ──→ Phase 5 (i18n)
```

## Resource Requirements

### Development Resources
- **Dev 1 (Backend)**: Python, FastAPI, MongoDB, Anthropic SDK -- Phases 1-3
- **Dev 2 (Frontend)**: React Native, Expo, Redux Toolkit, TypeScript -- Phases 4-5
- **Curriculum**: Question sourcing, model_points writing (parallel to all phases)

### Infrastructure
- **MongoDB**: 4 new collections (`questions`, `evaluations`, `user_progress`, `kalimat_cache`) -- no schema migration needed
- **Environment Variables**: No new env vars -- reuses existing `ANTHROPIC_API_KEY`, `KALEMAT_API_KEY`, `MONGO_URL`
- **New Prompt File**: `src/ansari/resources/prompts/evaluator_system.txt`

## Integration Points

### External Systems
- **Kalimat API** (`https://api.kalimat.dev/search`)
  - Integration Type: REST API (GET)
  - Phase: Phase 2
  - Fallback: `kalimat_fallback` field on question provides manual context
  - Caching: Results cached per question_id in MongoDB `kalimat_cache` collection
- **Claude API** (Anthropic)
  - Integration Type: REST API (POST)
  - Phase: Phase 2
  - Fallback: Retry once on JSON parse failure

### Internal Systems
- **Existing Auth** (JWT validation via `AnsariDB`)
  - Phase: Phase 3
- **Existing MongoDB** (connection via `AnsariDB`)
  - Phase: Phase 1
- **Existing i18n** (translation system in frontend)
  - Phase: Phase 5

## Validation Checkpoints
1. **After Phase 1**: All `test_training_db.py` tests pass. Questions load into MongoDB, query filters work.
2. **After Phase 2**: All `test_evaluator.py` tests pass. Run evaluator with 3 demo questions, verify grounded feedback. Second run uses cache.
3. **After Phase 3**: All `test_training_router.py` tests pass. curl all 4 endpoints, verify auth, XP calculation, level gating.
4. **After Phase 4**: Full E2E demo -- browser -> question -> answer -> feedback -> XP updates -> level progression.
5. **After Phase 5**: Switch language in app, verify all training strings translate. Test RTL layout.

## Post-Implementation Tasks
- [ ] Seed the 3 demo questions with curriculum-reviewed model_points
- [ ] Test all 3 demo scenarios with good and weak answers
- [ ] Prepare demo script and slides (PM)
- [ ] Add `reviewed` flag to question schema when scaling beyond manual curation
- [ ] Teacher dashboard for question/feedback management

## Approval
- [ ] Technical Lead Review
- [ ] Engineering Manager Approval
- [ ] Resource Allocation Confirmed

## Change Log
| Date | Change | Reason | Author |
|------|--------|--------|--------|
| 2026-04-18 | Initial plan | Hackathon kickoff | Team |
| 2026-04-18 | Added TDD, XP/leveling, caching, i18n, personas | Spec review feedback | Team |

## Notes
- Phase 4-5 (Frontend) are in the `ansari-frontend` repo, all other phases are in `ansari-backend`
- The curriculum team works in parallel -- they don't block Phase 1-3 development. Placeholder model_points are fine for dev/testing.
- The evaluator makes a non-streaming Claude call. This is intentionally simpler than the existing `AnsariClaude` streaming agent.
- TDD is a strict requirement: every backend feature must have a failing test before the implementation is written.
- The `reviewed` flag is deferred. All seeded questions are hand-curated. The flag will be added when the question bank scales beyond manual curation (e.g., YouTube ingestion pipeline).

---

## Amendment History
<!-- When adding a TICK amendment, add a new entry below this line in chronological order -->
