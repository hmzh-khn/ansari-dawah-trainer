# Specification: Dawah Trainer

## Metadata
- **ID**: spec-2026-04-18-dawah-trainer
- **Status**: draft
- **Created**: 2026-04-18

## Clarifying Questions Asked
- Q: What is the relationship between the Dawah Trainer and the existing Ansari chat? A: They are complementary -- Ansari answers questions as a da'ee, the Dawah Trainer evaluates whether a human trainee's answer is good. The trainer reuses Ansari's grounding architecture (Kalimat integration) for a different purpose.
- Q: What is the MVP scope for the hackathon demo? A: 10-15 curated questions, a practice interface, AI feedback grounded in Kalimat-retrieved sources, and a working leveling system. The full 30+ question bank, YouTube ingestion, and spaced repetition are post-hackathon.
- Q: Who approves feedback before it reaches trainees? A: The teacher is in the loop. Model_points are teacher-written, the evaluation rubric is teacher-approved, and the system prompt is designed by curriculum staff. Claude generates feedback within these teacher-defined guardrails -- it does not autonomously decide what is Islamically correct.
- Q: MongoDB or Postgres? A: MongoDB for the hackathon (already wired up). Schema should be clean enough to migrate to Postgres later for analytics/leaderboards.
- Q: Should Kalimat results be cached? A: Yes. Cache per question_id to avoid repeated API calls and protect against rate limits or timeouts during the demo.
- Q: Multiple languages? A: Yes, support i18n (internationalization). The existing Ansari app has RTL support and language selection. The Dawah Trainer should leverage this from the start -- questions and feedback should be translatable, and the UI should support RTL for Arabic.

## Problem Statement

Dawah tabling produces a recurring set of hard questions that da'ees must learn to answer well. There is no scalable tool for training. The three core problems:

1. **No structured question bank**: The questions da'ees encounter are tribal knowledge, not documented.
2. **No scalable practice mechanism**: Training requires senior da'ees' time one-on-one.
3. **No progression system**: Trainees are thrown into hard questions without building foundational skills.

Most dawah organizations have not deployed AI tools because LLMs hallucinate and misrepresent Islam. This project solves that by grounding every evaluation in texts retrieved from Kalimat -- a semantic search engine over the Quran and the six major hadith collections. The AI cannot invent sources; it can only explain what it retrieved.

## Current State

The Ansari backend provides:
- A conversational AI assistant that answers Islamic questions (agents: `Ansari`, `AnsariClaude`)
- Kalimat API integration via `SearchQuran` and `SearchHadith` tools that perform semantic search over authenticated Islamic texts
- FastAPI with JWT auth, MongoDB for users/threads/messages
- Claude and OpenAI integration with streaming responses and tool calling
- Prompt management system for loading system prompts from files

There is no training, evaluation, or practice functionality. The existing system generates answers; it does not evaluate them.

## Desired State

A practice simulator where:
1. A trainee browses a curated question bank of real dawah questions, tagged by topic and difficulty
2. The trainee selects a question, reads it, and types their free-text answer
3. The system retrieves relevant Quran ayat and hadith via Kalimat API (using the question's topic keywords)
4. Claude evaluates the trainee's answer against the retrieved sources using a structured rubric
5. The trainee receives structured feedback: scores on 4 dimensions (accuracy, citation, clarity, tone), strengths, improvements, model points missed, and the retrieved sources
6. XP is awarded based on scores, and difficulty unlocks progressively

The evaluation pipeline is the core innovation: Claude never generates Islamic content from scratch -- it only evaluates and explains texts that Kalimat retrieved first. The feedback it produces (strengths, improvements, model_points_missed) is constrained by teacher-defined guardrails: model_points are human-written, the rubric is teacher-approved, and Claude compares the trainee's answer against these artifacts rather than generating independent Islamic guidance.

## Personas

### Trainee (Primary User)
A da'ee in training who needs structured practice answering common dawah questions. They browse questions, type free-text answers, and receive AI-generated feedback grounded in authentic sources. They earn XP and unlock harder questions as they improve. They do **not** control what questions are available or what the "correct" answers are.

### Teacher / Supervisor (Secondary User)
An experienced da'ee or Islamic studies student who curates the question bank, writes model_points (the ideal answer key), reviews AI feedback for Islamic accuracy, and monitors trainee progress. The teacher is the human in the loop -- every piece of evaluative content that reaches the trainee flows through teacher-defined guardrails:
- **model_points**: written and reviewed by the teacher
- **evaluation rubric**: designed by curriculum staff
- **system prompt**: constrains Claude to evaluate against retrieved sources only
- **reviewed flag**: teacher must approve a question before it enters live scoring

For the hackathon, the teacher role is implicit (the curriculum team pre-populates the data). Post-hackathon, a teacher dashboard would make this explicit.

### Admin (Post-Hackathon)
Manages user accounts, system configuration, and the YouTube ingestion pipeline. Not needed for the hackathon.

## Stakeholders
- **Primary Users**: Trainee da'ees practicing for dawah tabling
- **Secondary Users**: Teachers/supervisors reviewing trainee progress and curating content
- **Technical Team**: 2 developers (1 backend, 1 frontend)
- **Curriculum Team**: 2 people sourcing questions, writing model points, reviewing Islamic accuracy
- **Business Owners**: PM / hackathon team lead

## Success Criteria
- [ ] Question bank of 10-15 real dawah questions seeded in the database, tagged by topic and difficulty
- [ ] `POST /evaluate` endpoint returns structured JSON feedback with scores, strengths, improvements, and retrieved sources
- [ ] Evaluation is grounded exclusively in Kalimat-retrieved texts (no invented sources)
- [ ] 3 demo scenarios work end-to-end with reviewed model_points
- [ ] API response time < 10s for evaluation (includes Kalimat + Claude calls)
- [ ] Existing Ansari chat functionality is unaffected
- [ ] All 4 leveling tiers functional with XP tracking and question unlocking
- [ ] i18n-ready: UI uses translation keys, RTL supported, feedback language matches trainee input
- [ ] All backend features developed TDD: tests written before implementation, all tests passing

## Constraints

### Technical Constraints
- Must integrate with existing Ansari backend (FastAPI, MongoDB, existing auth)
- Must use Kalimat API for Islamic text retrieval (existing `SearchQuran` and `SearchHadith` tools)
- Must use Claude API for evaluation (Anthropic SDK already in dependencies)
- Evaluation responses must be structured JSON (not free-text) for frontend parsing
- Kalimat API free tier may have rate limits -- responses should be cached per question
- **Strict TDD (Test-Driven Development)**: All backend code must be developed test-first. Write the failing test before writing the implementation. No feature code is merged without a corresponding test. This applies to DB methods, the evaluation pipeline, and all API endpoints.

### Business Constraints
- 24-hour hackathon timeline -- MVP only, no feature creep
- Curriculum bottleneck: model_points require human review, only 3 demo questions need full review
- All seeded questions are hand-curated and treated as approved (reviewed flag deferred)

## Assumptions
- Kalimat API key is available (free, instant approval at kalimat.dev)
- The existing Ansari backend can be extended without forking (new router + service alongside existing code)
- MongoDB is suitable for storing questions and evaluation results
- Claude can reliably return structured JSON when instructed via system prompt
- The existing `SearchQuran.run_as_string()` and `SearchHadith.run_as_string()` methods return sufficient context for evaluation

## Solution Approaches

### Approach 1: Parallel Module (Recommended)
**Description**: Add new router, service, and prompt files alongside the existing Ansari code. The evaluation pipeline calls `SearchQuran` and `SearchHadith` directly as library functions (not via Claude tool-calling), then makes a single non-streaming Claude API call for evaluation.

**Pros**:
- Zero risk to existing Ansari functionality
- Reuses existing search tools, auth, DB, and config
- Simpler than tool-calling flow (direct function calls + single Claude request)
- Easy to test independently

**Cons**:
- Some code duplication in Kalimat query building
- Separate from the conversational agent pattern

**Estimated Complexity**: Medium
**Risk Level**: Low

### Approach 2: Extend Existing Agent
**Description**: Create a new agent class (e.g., `AnsariEvaluator`) that extends `AnsariClaude` with evaluation-specific system prompt and tool calling.

**Pros**:
- Follows existing agent pattern
- Could leverage streaming for real-time feedback

**Cons**:
- Overcomplicates a request/response flow with streaming machinery
- Tool-calling adds latency and complexity for what is a straightforward pipeline
- Higher risk of breaking existing agent behavior

**Estimated Complexity**: High
**Risk Level**: Medium

## Open Questions

### Critical (Blocks Progress)
- [x] Which approach? **Approach 1: Parallel Module**
- [x] MongoDB or Postgres? **MongoDB** for the hackathon (already wired up). Design schema for future Postgres migration.

### Important (Affects Design)
- [x] Should evaluation results be stored in MongoDB? **Yes.** Required for XP calculation, progress tracking, and demo.
- [x] Multiple Kalimat queries per question? **Yes.** Quran and Hadith are separate API calls (`getText: 1` vs `getText: 2`). Both are called per evaluation.
- [x] Cache Kalimat results? **Yes.** Cache per question_id in MongoDB to avoid repeated API calls and protect against rate limits during the demo.

### Nice-to-Know (Optimization)
- [ ] Should the evaluator support multiple Claude models (e.g., Sonnet for speed, Opus for quality)?

## Performance Requirements
- **Evaluation Response Time**: < 10s end-to-end (Kalimat search + Claude evaluation)
- **Question List Response Time**: < 200ms
- **Concurrent Users**: Support 5-10 simultaneous evaluations (hackathon demo scale)

## Security Considerations
- Reuse existing JWT authentication -- all training endpoints require a valid token
- Trainee answers are stored in MongoDB -- no PII beyond what's already in the user model
- Claude system prompt prevents generation of Islamic content from scratch -- feedback is constrained by teacher-defined model_points and rubric
- The `reviewed` flag is deferred for now. All seeded questions are treated as available. Future work: add the reviewed flag to gate unverified questions out of live scoring when the question bank scales beyond hand-curated entries.

## Test Scenarios

### Functional Tests
1. **Happy path**: Submit a good answer to a question -> receive scores, strengths, sources
2. **Weak answer**: Submit a vague answer -> receive low scores with specific improvement suggestions
3. **Level gating**: Beginner trainee cannot see difficulty 3 questions
4. **XP progression**: After enough successful evaluations, trainee levels up and new questions unlock
5. **Invalid question ID**: Submit with nonexistent question_id -> 404 error
6. **Empty answer**: Submit blank answer -> validation error

### Non-Functional Tests
1. **Kalimat failure**: Kalimat API returns error -> graceful fallback (use kalimat_fallback field if available)
2. **Claude JSON parse failure**: Claude returns invalid JSON -> retry once, then error
3. **Rate limiting**: Multiple rapid evaluations -> responses remain consistent

## Dependencies
- **External Services**: Kalimat API (semantic search over Quran + Hadith), Claude API (Anthropic)
- **Internal Systems**: Existing Ansari auth, MongoDB, config (`Settings` class)
- **Libraries/Frameworks**: FastAPI, Anthropic SDK, requests (all already in pyproject.toml)
- **Reused Code**:
  - `SearchQuran` (`src/ansari/tools/search_quran.py`) -- `run_as_string()` method
  - `SearchHadith` (`src/ansari/tools/search_hadith.py`) -- `run_as_string()` method
  - `PromptMgr` (`src/ansari/util/prompt_mgr.py`) -- for loading evaluator system prompt
  - `AnsariDB` (`src/ansari/ansari_db.py`) -- for MongoDB access
  - `Settings` (`src/ansari/config.py`) -- for API keys and configuration

## Question Bank Schema (MongoDB Document)
```json
{
  "_id": "q001",
  "text": "Why do you believe God exists?",
  "topic": "existence_of_god",
  "secondary_topic": null,
  "difficulty": 1,
  "difficulty_note": "Clear answer, single main point, well-known daleel",
  "tags": ["theology", "basics", "tabling-common"],
  "topic_keywords": ["existence of God", "fitrah", "creation", "design"],
  "kalimat_fallback": null,
  "model_points": [
    "Fitrah - innate disposition toward recognizing God",
    "Argument from design - complexity of creation points to a Creator"
  ],
  "source": "common tabling question",
  "created_at": "2026-04-18T00:00:00Z"
}
```

*Note: The `reviewed` flag is deferred. For the hackathon, all seeded questions are hand-curated and treated as reviewed. The flag will be added when the question bank scales beyond manual curation (e.g., YouTube ingestion pipeline).*

**Topic categories (8)**:
`existence_of_god`, `prophethood`, `quran_authenticity`, `problem_of_evil`, `comparative_religion`, `islamic_practices`, `science_and_islam`, `misconceptions`

## Evaluation Rubric (4 Dimensions, 1-5 each)
- **Accuracy**: Does the answer correctly represent what the retrieved sources say?
- **Citation**: Did the trainee reference Quran or hadith, even paraphrased?
- **Clarity**: Is the explanation clear to a non-Muslim unfamiliar with Islam?
- **Tone**: Is the response warm, respectful, and inviting -- not defensive?

## Evaluation Response Schema
```json
{
  "scores": {"accuracy": 4, "citation": 3, "clarity": 5, "tone": 4},
  "overall": 4,
  "strengths": ["Clear explanation of tawheed", "Good use of logical argument"],
  "improvements": ["Could reference Surah Al-Ikhlas directly", "Add a hadith on fitrah"],
  "model_points_missed": ["Fitrah - natural disposition toward God"],
  "retrieved_sources_used": ["Surah 112:1-4", "Sahih Bukhari 1359"]
}
```

## Leveling System (MVP -- all 4 levels functional)
| Level | XP Range | Questions Unlocked | XP Formula |
|-------|----------|-------------------|------------|
| Beginner | 0-100 | Easy (difficulty 1) only | score x 1.0 |
| Intermediate | 100-300 | Easy + Medium (1-2) | score x 1.5 |
| Advanced | 300-700 | All questions | score x 2.0 |
| Expert | 700+ | All + expert challenges | score x 2.5 |

All 4 levels are functional in the MVP. The question list endpoint filters by the trainee's current level. XP is stored per user in MongoDB and updated after each evaluation. The frontend shows a progress bar with the current level and XP toward the next threshold.

## Risks and Mitigation
| Risk | Probability | Impact | Mitigation Strategy |
|------|------------|--------|-------------------|
| LLM hallucination / misrepresentation of Islam | Medium | Critical | Kalimat grounding prevents invented sources. model_points require human review. reviewed flag gates unverified questions. |
| Kalimat returns poor results for philosophical questions | Medium | High | Write kalimat_fallback field for known weak cases. Test every demo question against Kalimat. |
| Claude returns invalid JSON | Low | Medium | Wrap parse in try/catch. Retry once with "Return only valid JSON." Log failures. |
| Curriculum bottleneck blocks development | High | Medium | Engineers use placeholder model_points for dev/testing. Only 3 demo questions need reviewed=true. |
| Kalimat API rate limits during demo | Low | High | Cache Kalimat responses per question_id. Only call API once per question, not per attempt. |

## References
- Handoff document: `dawah_trainer_handoff.docx` (project root)
- Implementation plan: `dawah_trainer_plan.md` (project root)
- Kalimat API: https://kalimat.dev
- Existing search tools: `src/ansari/tools/search_quran.py`, `src/ansari/tools/search_hadith.py`

## Approval
- [ ] Technical Lead Review
- [ ] Product Owner Review
- [ ] Stakeholder Sign-off

## i18n (Internationalization)
The Dawah Trainer supports multiple languages from the start, leveraging the existing Ansari frontend's RTL support and language selection. For the hackathon:
- UI strings use the existing i18n system (translation keys, not hardcoded English)
- Question text is stored in the default language (English) with the schema supporting future `text_ar`, `text_ur` fields
- Claude evaluation feedback is returned in the language of the trainee's answer (Claude auto-detects)
- RTL layout support inherited from the existing Ansari frontend

Post-hackathon: full Arabic and Urdu question bank translations, localized model_points.

## Notes
- The project name "Dawah Trainer" is the hackathon branding. It may be integrated into Ansari as a "Practice Mode" post-hackathon.
- The evaluation system prompt is the most important piece of code -- it determines the quality and Islamic integrity of every feedback response.
- The teacher-in-the-loop model is central to Islamic integrity: Claude evaluates within teacher-defined guardrails (model_points, rubric, grounding constraint), not autonomously.
- Post-hackathon roadmap includes: YouTube ingestion pipeline, spaced repetition, user analytics, teacher dashboard, mobile app, `reviewed` flag for question gating, and formal collaboration with the Ansari team.

---

## Amendments
<!-- When adding a TICK amendment, add a new entry below this line in chronological order -->
