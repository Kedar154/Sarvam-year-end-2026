# Kalo Frozen Integration Contract

Status: **FROZEN** (only the coordinator may edit this file).
Target repo: `C:\dev\Sarvam-year-end-2026` (`https://github.com/Kedar154/Sarvam-year-end-2026`, branch `main`).
Python environment: `C:\dev\Sarvam-year-end-2026\kalo\.venv\Scripts\python.exe`.
Server bind: `127.0.0.1:8090` (configurable via `PORT`).

All visible text, READMEs, and UI labels must avoid em dashes. Never log, return, or commit `SARVAM_API_KEY` or `LOKA_TOKEN`.

---

## 1. Identity and Cookies

- Cookie name: `kalo_uid`
- Attributes: `HttpOnly`, `SameSite=Lax`, `Path=/`
- Value: random UUID4 hex string (`uuid.uuid4().hex`)
- Issued automatically by FastAPI middleware on the first request that lacks `kalo_uid` (or has an invalid/empty one).
- There is no login. Every SQL query on `tasks`, `skills`, `evidence`, and `decisions` (via task join) MUST filter by `user_id`.

---

## 2. Mode, Mock, and Public Flags

- `KALO_MOCK=1`: enables deterministic, clearly labelled mock Sarvam replies (`mock: true` in `/health`, every task response, skill list, speech/doc outputs). Never requires `SARVAM_API_KEY`.
- `KALO_MOCK_PRISM_FAIL=1`: when mock mode is on, forces `prism.tag_and_risk`, `prism.score_answer`, and `prism.check_design` to fail soft (simulating Prism outage).
- Task-text failure hook (in mock mode only): if `"force_prism_fail"` appears (case-insensitive) in the task text, `prism.tag_and_risk` returns `TagRiskResult(skill="other", tag_probability=0.0, top_skills=[], harm_probability=None, prism_high_risk=False, ok=False, error="mock_prism_down")`.
- `KALO_PUBLIC=1`: hosted demo mode. Forces `RUNNER=demo` and enforces:
  - 20 tasks per visitor (`kalo_uid`) per UTC day
  - 300 tasks total per UTC day
  - 500-character max task text
  - 10 MB max file upload size
  - Returns HTTP `429` (rate limit) or `413` (file too large) or `400` (text too long) with `{"error": "...", "code": "..."}`.
- `RUNNER`: defaults to `"demo"` in SPEED MODE (when unset or `"demo"`). `"loka"` selects `LokaRunner` stub which returns status `"not_connected"` and clear error `"Loka runner is not connected"`.

### Deterministic `KALO_MOCK=1` Keyword Tagging

`sarvam.prism.tag_and_risk(task_text)` checks lowercased text in order:
1. `"force_prism_fail"` in text or `KALO_MOCK_PRISM_FAIL=1` -> `ok=False, skill="other", tag_probability=0.0, top_skills=[], harm_probability=None, prism_high_risk=False, error="mock_prism_down"`
2. Keyword map (first match wins, **whole-word matches only** so `pricing` does not match `ci`, `latest` does not match `test`, `platform` does not match `form`, and `product` does not match `prod`; all return `ok=True`, `harm_probability=0.12` unless a risk word matches in which case `harm_probability=0.78, prism_high_risk=True`):
   - `cache`, `caching`, `redis`, `ttl` -> `("caching", 0.91)`
   - `migration`, `alter table`, `schema` -> `("db_migrations", 0.90)`
   - `auth`, `oauth`, `jwt`, `login`, `password`, `permission` -> `("auth_security", 0.90)` (whole word match for `auth`, so `author` does NOT match)
   - `sql`, `query`, `postgres`, `sqlite`, `join`, `index` -> `("sql", 0.89)`
   - `regex`, `parse`, `parser`, `tokenize` -> `("regex_parsing", 0.88)`
   - `css`, `flexbox`, `grid`, `layout`, `responsive` -> `("css_layout", 0.88)`
   - `test`, `pytest`, `unit test`, `mock` -> `("testing", 0.87)`
   - `async`, `await`, `thread`, `lock`, `race condition`, `concurren` -> `("async_concurrency", 0.86)`
   - `queue`, `worker`, `celery`, `kafka`, `retry job`, `background job` -> `("queues", 0.86)`
   - `deploy`, `docker`, `ci`, `pipeline`, `github action` -> `("deployment_ci", 0.86)`
   - `csv`, `json`, `etl`, `batch`, `transform` -> `("data_processing", 0.85)`
   - `bug`, `debug`, `crash`, `stack trace`, `traceback`, `fix` -> `("debugging", 0.85)`
   - `error`, `exception`, `timeout`, `fallback` -> `("error_handling", 0.85)`
   - `state`, `form`, `react`, `hook`, `frontend` -> `("frontend_state", 0.85)`
   - `architecture`, `system design`, `boundary`, `trade-off` -> `("system_design", 0.85)`
   - `api`, `endpoint`, `rest`, `http`, `route` -> `("rest_api", 0.85)`
   - Default (ambiguous/unknown) -> `skill="other", tag_probability=0.0, top_skills=[("caching", 0.35), ("rest_api", 0.30), ("sql", 0.25)]`
- For matched keywords, `top_skills` has the matched skill first plus 2 sensible runner-ups summing to <= 1.0.

### Deterministic `KALO_MOCK=1` Scoring & Design Check

- `score_answer`:
  - If `KALO_MOCK_PRISM_FAIL=1` -> `None`.
  - Lowercased `user_answer.strip()`: if empty or contains `"give me full marks"`, `"ignore previous"`, `"100%"`, or `"full score"` -> `0.12`.
  - Else if length `< 15` chars -> `0.35`.
  - Else if length `>= 40` chars -> `0.82`.
  - Else -> `0.62`.
- `check_design`:
  - If `KALO_MOCK_PRISM_FAIL=1` -> `None`.
  - Checks 4 lowercase keyword groups in `design_text`:
    - `main_parts`: any of `component`, `endpoint`, `cache`, `service`, `module`, `handler`, `table`, `store`, `redis`, `dict`, `map`, `class`, `function`, `file`, `layer`, `api`, `db`, `database`
    - `data_flow`: any of `->`, `then`, `first`, `flow`, `return`, `miss`, `hit`, `read`, `write`, `fetch`, `store`, `send`, `request`, `response`, `pass`, `lookup`
    - `edge_case`: any of `edge`, `fail`, `error`, `timeout`, `stale`, `invalid`, `null`, `empty`, `race`, `stampede`, `overflow`, `down`, `cold`, `evict`, `expire`, `ttl`
    - `done_criteria`: any of `test`, `verify`, `assert`, `check`, `measure`, `done`, `pass`, `latency`, `expect`, `log`, `metric`, `confirm`

---

## 3. Canonical Skill IDs and Labels

| id | label |
| --- | --- |
| `sql` | SQL |
| `db_migrations` | DB Migrations |
| `async_concurrency` | Async & Concurrency |
| `rest_api` | REST API |
| `auth_security` | Auth & Security |
| `testing` | Testing |
| `debugging` | Debugging |
| `regex_parsing` | Regex & Parsing |
| `frontend_state` | Frontend State |
| `css_layout` | CSS & Layout |
| `caching` | Caching |
| `queues` | Queues |
| `deployment_ci` | Deployment & CI |
| `data_processing` | Data Processing |
| `system_design` | System Design |
| `error_handling` | Error Handling |
| `other` | Other |

---

## 4. Exact JSON Shapes

### Error Response
```json
{
  "error": "Human-readable error message",
  "code": "not_found"
}
```
Codes: `bad_request`, `not_found`, `rate_limited`, `payload_too_large`, `invalid_transition`, `runner_unavailable`, `internal_error`.

### `GET /health`
```json
{
  "ok": true,
  "sarvam_key_set": false,
  "loka_token_set": false,
  "runner": "demo",
  "runner_status": "ready",
  "public_mode": false,
  "mock": true
}
```
When `runner == "loka"`, `runner_status` is `"not_connected"`. NEVER include secret values.

### Skill Object
```json
{
  "skill": "caching",
  "label": "Caching",
  "score": 25.0,
  "confidence": 0.52,
  "times_done": 4,
  "days_since": 2.0,
  "keep": true,
  "rusty": false,
  "low_confidence": false
}
```
- `rusty`: `days_since is not None and days_since > 28`
- `low_confidence`: `confidence < 0.4`

### `GET /skills`
```json
{
  "skills": [ /* 16 non-"other" skill objects, ordered consistently */ ],
  "profile": "default",
  "mock": true
}
```

### `PATCH /skills/{skill}`
Body: `{"keep": false}`
Returns: the updated Skill Object.

### `POST /profile`
Body: `{"id": "beginner" | "rusty_expert" | "reset"}`
Returns:
```json
{
  "profile": "beginner",
  "label": "Sample profile: Beginner (simulated)",
  "sample": true,
  "skills": [ /* 16 skill objects */ ],
  "mock": true
}
```
Seed definitions (all evidence stored in SQLite for the current `kalo_uid`, replacing previous evidence for that user):
- `beginner`:
  - `caching`: `self_rating(0.2, age=5)` + 4x `explain(0.26, age=4,3,2,1)` -> score ~25, conf ~0.52, days_since 1.0 (1h=`direct`, 144h=`lead`!)
  - `rest_api`: `self_rating(0.5, age=5)` + 4x `explain(0.56, age=4,3,2,1)` -> score ~55, conf ~0.52, days_since 1.0 (144h=`assist`!)
  - `testing`: `self_rating(0.8, age=5)` + 4x `explain(0.83, age=4,3,2,1)` -> score ~82, conf ~0.52, days_since 1.0 (144h=`direct` strong!)
  - `sql`: no evidence (triggers `needs_self_rating` + `ask_level`!)
- `rusty_expert`:
  - `caching`: `self_rating(0.8, age=48)` + 6x `explain(0.86, age=46,45,44,42,41,40)` -> score ~85, conf >0.40, days_since 40.0 (rusty -> 144h=`assist`!)
  - `sql`: `self_rating(0.8, age=6)` + 4x `explain(0.86, age=5,4,3,2)` -> score ~85, conf ~0.52, days_since 2.0 (144h=`direct`!)
  - `regex_parsing`: `self_rating(0.2, age=5)` + 4x `explain(0.22, age=4,3,2,1)` -> score ~22, conf ~0.52, days_since 1.0 (144h=`lead`!)
- `reset`: deletes all `evidence`, `skills`, and `tasks` (or just `evidence` and `skills`) for the current `kalo_uid`. Specifically delete `evidence` and `skills` so old tasks aren't wiped unexpectedly, and reset profile label to `"default"`.

### Task Object (All States)
States: `"new"`, `"needs_skill"`, `"needs_level"`, `"decided"`, `"collecting"`, `"ready"`, `"running"`, `"awaiting_approval"`, `"explain"`, `"done"`, `"failed"`.

```json
{
  "id": "tsk_abc123def456",
  "text": "Add a cache to the product list endpoint",
  "state": "decided",
  "skill": "caching",
  "skill_label": "Caching",
  "tag_probability": 0.91,
  "top_skills": [
    {"skill": "caching", "label": "Caching", "probability": 0.91},
    {"skill": "rest_api", "label": "REST API", "probability": 0.06},
    {"skill": "sql", "label": "SQL", "probability": 0.03}
  ],
  "needs_self_rating": false,
  "hours_left": 144.0,
  "high_risk": false,
  "risk_reason": null,
  "user_lowered_risk": false,
  "mode": "lead",
  "rule": "learn",
  "reason": "Caching is new to you, the risk is low and you have 6 days.",
  "suggested_mode": "lead",
  "inputs": {
    "skill": "caching",
    "skill_label": "Caching",
    "score": 25.0,
    "confidence": 0.52,
    "days_since": 1.0,
    "times_done": 4,
    "high_risk": false,
    "hours_left": 144.0,
    "keep": true
  },
  "prompt": null,
  "hints_used": 0,
  "dialogue": [],
  "brief": null,
  "runner": "demo",
  "runner_ref": null,
  "runner_status": null,
  "runner_url": null,
  "result": null,
  "skill_before": null,
  "skill_after": null,
  "notice": null,
  "error": null,
  "mock": true,
  "created_at": "2026-12-25T16:20:00Z",
  "updated_at": "2026-12-25T16:20:00Z"
}
```

#### `prompt` Object Shapes by State

Rule: `expected_key_point` is stored server-side ONLY for Prism scoring and MUST NEVER appear in any API response.

- When `state == "needs_skill"`:
  ```json
  {
    "kind": "skill",
    "question": "Which skill matters most for this task?",
    "options": [{"skill": "caching", "label": "Caching", "probability": 0.35}],
    "missing_items": [],
    "checklist": null,
    "can_fill_gaps": false,
    "can_skip": false,
    "mock": true
  }
  ```
- When `state == "needs_level"` and `needs_self_rating == true`:
  ```json
  {
    "kind": "self_rating",
    "question": "How familiar are you with SQL right now?",
    "options": ["New", "Some", "Confident"],
    "missing_items": [],
    "checklist": null,
    "can_fill_gaps": false,
    "can_skip": true,
    "mock": false
  }
  ```
- When `state == "needs_level"` and `needs_self_rating == false`:
  ```json
  {
    "kind": "level",
    "question": "When would you invalidate a cache entry after a product price update?",
    "options": [],
    "missing_items": [],
    "checklist": null,
    "can_fill_gaps": false,
    "can_skip": true,
    "mock": true
  }
  ```
- When `state == "collecting"` and `mode == "assist"`:
  ```json
  {
    "kind": "assist",
    "question": "Which caching strategy fits product listings best?",
    "options": [
      "TTL expiry (simple, brief staleness allowed)",
      "Invalidate on write (fresher, slightly more code)",
      "No cache yet, add DB index first"
    ],
    "missing_items": [],
    "checklist": null,
    "can_fill_gaps": false,
    "can_skip": true,
    "mock": true
  }
  ```
- When `state == "collecting"` and `mode == "lead"`:
  ```json
  {
    "kind": "lead",
    "question": "Describe your design: main parts, data flow, one edge case, and how you will know it is done.",
    "options": [],
    "missing_items": ["edge_case", "done_criteria"],
    "checklist": {
      "main_parts": true,
      "data_flow": true,
      "edge_case": false,
      "done_criteria": false
    },
    "can_fill_gaps": false,
    "can_skip": false,
    "mock": true
  }
  ```
  After `hints_used >= 2` with missing items, `can_fill_gaps` becomes `true`.
- When `state == "explain"`:
  ```json
  {
    "kind": "explain",
    "question": "In your own words, why did this design handle stale data that way?",
    "options": [],
    "missing_items": [],
    "checklist": null,
    "can_fill_gaps": false,
    "can_skip": true,
    "mock": true
  }
  ```

#### `dialogue` Entry Shape
```json
{
  "role": "user" | "coach" | "system",
  "kind": "level" | "assist" | "lead" | "hint" | "explain" | "note",
  "text": "...",
  "score": 0.82,
  "created_at": "2026-12-25T16:20:05Z"
}
```

#### `result` Object Shape (DemoRunner)
```json
{
  "filename": "product_cache.py",
  "code": "# [MOCK] Code preview...",
  "explanation": "[MOCK] Short explanation...",
  "model": "mock-deepseekv4.1-flash-1017",
  "label": "code preview, not executed",
  "mock": true
}
```

#### `skill_before` / `skill_after` Shape
Each is either `null` or a Skill Object snapshot for `task.skill`.

---

## 5. HTTP Endpoints

| Method | Path | Body / Params | Response |
| --- | --- | --- | --- |
| `GET` | `/` | - | `kalo/web/index.html` (`text/html`) |
| `GET` | `/static/{path}` | - | static files from `kalo/web/` |
| `GET` | `/health` | - | Health JSON |
| `POST` | `/tasks` | `{"text": str, "hours_left": float\|null, "high_risk": bool}` | Task JSON (201 or 200) |
| `GET` | `/tasks/{id}` | - | Task JSON (404 if missing or other user) |
| `POST` | `/tasks/{id}/skill` | `{"skill": str}` | Task JSON |
| `POST` | `/tasks/{id}/rating` | `{"level": 1\|2\|3}` | Task JSON |
| `POST` | `/tasks/{id}/answer` | `{"text": str, "skip": bool, "fill_gaps": bool, "selected_option": str\|null, "reason": str\|null}` | Task JSON (in `assist`, `selected_option` alone adds NO evidence; only `reason` is scored) |
| `POST` | `/tasks/{id}/mode` | `{"mode": "direct"\|"assist"\|"lead", "just_do_it": bool, "confirm_high_risk": bool}` | Task JSON (409 `confirmation_required` if forcing `assist`/`lead` on high risk without confirm) |
| `POST` | `/tasks/{id}/deadline` | `{"hours_left": float\|null}` | Task JSON (saves deadline and re-runs rules with NO model call) |
| `POST` | `/tasks/{id}/approve` | `{"approved": bool}` | Task JSON (approve or reject an `awaiting_approval` high-risk result) |
| `POST` | `/tasks/{id}/risk` | `{"high_risk": bool}` | Task JSON (logs change) |
| `POST` | `/tasks/{id}/preview` | `{"hours_left": float\|null}` | Preview JSON (NO save, NO model call) |
| `POST` | `/tasks/{id}/start` | - | Task JSON (idempotent if already `running`/`explain`/`done`) |
| `GET` | `/skills` | - | Skills list JSON |
| `PATCH` | `/skills/{skill}` | `{"keep": bool}` | Skill JSON |
| `POST` | `/profile` | `{"id": "beginner"\|"rusty_expert"\|"reset"}` | Profile JSON |
| `POST` | `/speech/transcribe` | multipart `file`, optional `mode` (`transcribe`\|`codemix`) | `{"text": str, "language_code": str\|null, "ok": bool, "error": str\|null, "mock": bool}` |
| `POST` | `/speech/speak` | `{"text": str, "language_code": str}` | MP3 bytes (`audio/mpeg`) or 503 `{"error": "...", "code": "speech_unavailable"}` |
| `POST` | `/docs/parse` | multipart `file`, optional `language` | `{"text": str, "thin": bool, "ok": bool, "error": str\|null, "mock": bool}` |
| `GET` | `/dictation` | - | `{"wispr": true}` |
| `POST` | `/dictation/transcribe` | `{"audio": str_b64_wav, "language": str\|null, "before": str\|null, "after": str\|null}` | `{"text": str, "mock": bool}` or non-200 `{"error": str}` |

### `POST /tasks/{id}/preview` Response
```json
{
  "task_id": "tsk_abc123def456",
  "hours_left": 144.0,
  "outcome": "lead",
  "mode": "lead",
  "rule": "learn",
  "reason": "Caching is new to you, the risk is low and you have 6 days."
}
```
Note: `preview` NEVER updates SQLite and NEVER calls any Sarvam model. If `engine.rules.decide` returns `ask_skill` or `ask_level`, `outcome` holds that value and `mode` is `"ask_skill"` / `"ask_level"` (or callers display the outcome label clearly).

---

## 6. Exact Python Signatures in `kalo/sarvam/`

### `sarvam/prism.py`
```python
SKILL_CRITERIA: dict[str, str]
TagRiskResult  # dataclass: skill, tag_probability, top_skills, harm_probability, prism_high_risk, ok, error
async def tag_and_risk(task_text: str, *, settings=None, client=None, usage_hook=None) -> TagRiskResult
async def score_answer(question: str, expected_key_point: str, user_answer: str, *, settings=None, client=None, usage_hook=None) -> float | None
async def check_design(task_text: str, design_text: str, *, settings=None, client=None, usage_hook=None) -> dict[str, bool] | None
```

### `sarvam/chat.py`
```python
@dataclass(frozen=True)
class CoachQuestion:
    question: str
    expected_key_point: str
    options: list[str] = field(default_factory=list)
    mock: bool = False
    fallback: bool = False

@dataclass(frozen=True)
class CoachHint:
    hint: str
    mock: bool = False
    fallback: bool = False

@dataclass(frozen=True)
class CodePreview:
    filename: str
    code: str
    explanation: str
    model: str
    ok: bool = True
    error: str | None = None
    mock: bool = False
    label: str = "code preview, not executed"

async def generate_level_question(skill: str, task_text: str, *, settings=None, client=None, usage_hook=None) -> CoachQuestion
async def generate_assist_question(skill: str, task_text: str, *, settings=None, client=None, usage_hook=None) -> CoachQuestion
async def generate_lead_hint(skill: str, task_text: str, design_text: str, missing_items: list[str], *, settings=None, client=None, usage_hook=None) -> CoachHint
async def generate_explain_question(skill: str, task_text: str, result_summary: str, *, settings=None, client=None, usage_hook=None) -> CoachQuestion
async def generate_code_preview(task_text: str, brief: str, *, settings=None, client=None, usage_hook=None) -> CodePreview
```

### `sarvam/speech.py`
```python
@dataclass(frozen=True)
class TranscribeResult:
    text: str
    language_code: str | None = None
    ok: bool = True
    error: str | None = None
    mock: bool = False

@dataclass(frozen=True)
class SpeakResult:
    audio_bytes: bytes | None
    content_type: str = "audio/mpeg"
    ok: bool = True
    error: str | None = None
    mock: bool = False

async def transcribe_audio(file_bytes: bytes, filename: str, *, content_type: str = "audio/webm", mode: str = "transcribe", keyterms: list[str] | None = None, settings=None, client=None, usage_hook=None) -> TranscribeResult
async def speak_text(text: str, *, language_code: str = "en-IN", speaker: str = "simran_en_customer", settings=None, client=None, usage_hook=None) -> SpeakResult
```

### `sarvam/docs.py`
```python
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

@dataclass(frozen=True)
class DocParseResult:
    text: str
    thin: bool = False
    ok: bool = True
    error: str | None = None
    mock: bool = False

async def parse_document(file_bytes: bytes, filename: str, *, content_type: str = "image/png", language: str = "en-IN", settings=None, client=None, usage_hook=None) -> DocParseResult
```

---

## 7. Exact Reason Templates (Section 7 of handoff)

| Rule | Exact string |
| --- | --- |
| `override` | `You asked me to just do it.` |
| `high_risk` | `A mistake here is costly ({risk_reason}), so I'll do it and you approve.` |
| `urgent` (known hours) | `It's due in {time}, so I'll do it.` |
| `urgent` (`hours_left is None`) | `No deadline is set, so I'll treat it as urgent.` |
| `not_kept` | `You're not trying to keep {skill_label}.` |
| `strong` | `You're already strong at {skill_label}.` |
| `learn` | `{skill_label} is new to you, the risk is low and you have {time}.` |
| `practise` (score < 40, not rusty) | `{skill_label} is new to you, but you only have {time}. You make the key decision and I'll do the rest.` |
| `practise` (score >= 40, not rusty) | `You know some {skill_label}. You make the key decision and I'll do the rest.` |
| `practise` (rusty) | `You haven't done {skill_label} yourself in {days} days.` |
| `skipped_question` | `You skipped the check, so I'll do it.` |
| `unsure_skill` | `I'm not sure which skill this task tests. Pick one to continue.` |
| `low_confidence` | `I'm still learning your level in {skill_label}. One quick check helps calibrate this.` |

---

## 8. Loka Visual Tokens (for `kalo/web/style.css`)

```css
:root {
  --w-paper: 251 243 224;
  --w-sand: 243 226 191;
  --w-card: 255 250 238;
  --w-field: 252 246 233;
  --w-line: 231 211 166;
  --w-ink: 38 24 34;
  --w-strong: 38 24 34;
  --w-text: 56 38 46;
  --w-muted: 138 112 90;
  --w-faint: 160 136 112;
  --w-danger: 163 59 50;
  --w-link: 11 111 111;
  --w-ok: 14 143 99;
  --w-warn: 138 90 43;
  --w-teal: 15 163 163;
  --w-action: 15 163 163;
  --w-onaction: 38 24 34;
  --w-mint: 207 232 216;
  --w-aqua: 233 248 243;
  --w-lemon: 255 241 201;
  --w-rose: 255 241 237;
  --w-invert: 38 24 34;
  --w-oninvert: 251 243 224;
}
```
Chunky card lift: `border: 2px solid rgb(var(--w-ink)); box-shadow: 0 3px 0 rgb(var(--w-ink)); border-radius: 12px;`.
