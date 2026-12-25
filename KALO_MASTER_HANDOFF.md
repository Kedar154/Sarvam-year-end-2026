# Kalo: master handoff for the coding agent

Written 25 Dec 2026. This merges two earlier plans (the Kalo build plan and the "Loka x Sarvam Teaching Subsystem" handover). Where they disagreed, section 3 records the decision. **If any older document conflicts with this one, this one wins.**

---

## 0. Instructions for you, the coding agent

**Goal:** build Kalo, a skill layer on top of Loka, and take it to a tested, demo-ready hackathon submission.

**Hard deadline:** 30 Dec 2026, 12:00 AM IST. Treat 29 Dec, 6 PM IST as the real one.

Rules you must follow:

1. **Work in phase order (section 14).** Do not start a phase until the previous phase's gate passes. Paste the real command output when you claim a gate has passed.
2. **Do not edit Rust or SQL.** Nothing in `api/`, `agent/`, `shared/`, `desktop/` or `migrations/`. If you think you need to, stop and ask.
3. **An AI model never picks the mode.** `engine/rules.py` does. Models only supply labels and text.
4. **Never invent results.** No fake eval numbers, fake users, or "should work". Unrun means "not run".
5. **Secrets:** `SARVAM_API_KEY` and `LOKA_TOKEN` live only in `kalo/.env`, which is gitignored. Never log them, send them to the browser, or commit them. If a key is missing, ask the human to add it to the file. Do not ask them to paste it in chat.
6. **Fail soft.** Every external call has a timeout and a fallback from section 11.
7. **Commit at every gate**, with an honest message. Commit at least once each day from 25 to 29 Dec (IST), because the hackathon scores daily commits.
8. **Loka house style for files in `frontend/`:** no code comments, no em dashes in visible text, use existing `w-*` colour tokens, respect `prefers-reduced-motion`.
9. **Keep it small.** No React rewrite, vector database, message queue, user accounts or Docker setup unless this file asks for it.
10. **Stop and ask the human** when a credential is needed, when a gate fails three times for the same reason, before pushing to a public repo for the first time, or before spending more than 200 credits in one run.

Before writing any Sarvam call, read https://docs.sarvam.ai/api/developer-tools/build-with-ai.md. Do not rely on memory for Sarvam's API.

---

## 1. What Kalo is

> A workspace of coding agents that decides how much of each task you should do yourself, so AI saves you time without making you forget your skills.

- **Kalo = Loka + the skill layer.** Loka runs the agents. Kalo decides before the agent starts.
- **User:** developers and students who code with AI daily.
- **Track:** Learn a New Skill (Resolution 04).
- **The proof, in one demo:** same task, same person, two deadlines. Due in 1 hour, Kalo does it. Due next week, the user leads.

| Mode | Internal id | User does | Kalo does |
| --- | --- | --- | --- |
| Direct | `direct` | Approves the result | Everything |
| Assist | `assist` | Makes the key decision (1-2 questions) | The rest |
| You lead | `lead` | Describes the design and workflow | Gives hints, then builds only what was described |

Names in the friend's handover map as: `direct_helping` = `direct`, `partial_assist` = `assist`, `teaching_mode` = `lead`. Use only the short ids in code.

**Kalo is not** a tutor with lessons, a quiz app, or a tool that refuses to work. "Just do it" is always one click away.

---

## 2. What is verified and what is not

Tested on 25 Dec 2026 on Linux, Loka commit `da98a18`:

| Claim | Status |
| --- | --- |
| `cargo build -p loka-api -p loka-agent` works on Linux | **Verified**, about 5 min on 2 cores |
| `loka-api` starts and applies all 197 migrations | **Verified**, on Postgres 16 (docs ask for 17) |
| Python can create an agent, create a write token, then call `create_quest` and `list_quests` at `/mcp` | **Verified** with no Loka changes |
| Loka accepts an agent with `cli: "omp"`, `model: "sarvam/glm5.3"` | **Verified that it saves only**, never run |
| Section 6 engine code | **Verified**, 7 tests pass |
| `godofwar1007/loka` is identical to upstream `Warlord-K/loka` at `da98a18` | **Verified** on 25 Dec, no new work in it yet |
| Next.js proxies `/api/*`, so extra rewrites can send dictation to Python | **Verified by reading code**, not run |
| A quest running from start to finish | **Not tested** |
| GLM-5.3 driving `omp` inside Loka | **Not tested. Highest risk** |
| Loka frontend and runner on Linux or WSL | **Not tested** |
| Any live Sarvam call from this project | **Not tested**, no key was available |

Two facts that rule out tempting shortcuts:

- **Do not use Claude Code hooks in `~/.claude/settings.json`.** Loka starts quests with `--setting-sources project,local` and chat turns with an empty value, so personal hooks never load.
- **The installed Mac app (DMG) will not pick up edits to `next.config.mjs`.** Its frontend is already built. To use the mic wiring in section 10, run Loka's frontend from source.

---

## 3. Decisions where the two plans disagreed

| Topic | Decision | Why |
| --- | --- | --- |
| Who picks the mode | Fixed rules. Prism only tags the skill, flags risk and scores answers | The owner asked for a system that is not "trust me bro" |
| Prism choosing the mode | Kept **only as a comparison** in the eval | Lets us show rules against Prism |
| Urgent | Under 4 hours, or unknown | Safer than 2 hours |
| Far | 48 hours or more | Teaching needs real slack |
| Production work | Always Direct, plus review and approval | High risk is never handed back |
| Confidence maths | Section 6 formula | Uses all evidence, fades with time, already tested |
| Prism answer to number | Probability-weighted levels 10, 30, 55, 75, 92 (from the friend's plan) | Smoother than taking the top level |
| Storage | SQLite through Python's `sqlite3` | One file, no server, safe with parallel requests |
| Where code lives | `kalo/` folder inside the Loka fork | Mic wiring needs the fork, and it stays one repo |
| Port | 8090 | From the friend's plan |
| Loka connection | `create_quest` at `/mcp` | Tested. No frontend prompt patching needed |
| When the user answers | **In Kalo, before the quest is created** | Works the same locally and hosted, and does not depend on an agent pausing correctly |
| HTTP client | `httpx` for every Sarvam call | Easy to mock and time out |

---

## 4. Architecture

```
Browser (Kalo page, mic, photo)
        |
        v
kalo/ FastAPI on 127.0.0.1:8090
  1. Prism tags the skill and flags risk
  2. Skill ledger returns score, confidence, familiarity
  3. Fixed rules pick the mode
  4. Sarvam 105B asks questions and gives hints (assist, lead)
  5. Brief builder writes the quest brief
        |
        v
Runner (one interface, two versions)
  LokaRunner  -> POST /mcp create_quest -> Loka agent -> GLM-5.3 or Claude Code
  DemoRunner  -> GLM-5.3 on Token Factory, no Loka (hosted demo)
        |
        v
  6. Explain-back, by voice or text -> Prism scores it -> ledger updates
```

### Repo layout

```
<loka-fork>/
  kalo/
    app.py               FastAPI app and routes
    config.py            env vars and timeouts
    flow.py              task state machine (section 8)
    engine/
      __init__.py
      rules.py           section 6
      skills.py          section 6
      store.py           SQLite
      risk.py            fixed risk signals
    sarvam/
      client.py          httpx, auth, retries, usage log
      prism.py  chat.py  speech.py  docs.py
    runners/
      base.py  loka.py  demo.py
    prompts/             plain .md files
    web/                 index.html, app.js, style.css
    evals/               tasks.json, labels/, run.py, results/
    tests/
    smoke.py
    requirements.txt  .env.example  README.md
  frontend/              Loka UI, only the section 10 edits
```

`requirements.txt`: `fastapi`, `uvicorn[standard]`, `httpx`, `pydantic`, `python-multipart`, `python-dotenv`, `pytest`, `pytest-asyncio`. Python 3.11 or later.

### `.env.example`

```
SARVAM_API_KEY=
SARVAM_BASE_URL=https://api.sarvam.ai
CODING_MODEL=deepseekv4.1-flash-1017
CODING_MODEL_FINAL=glm5.3
COACH_MODEL=sarvam-105b
RUNNER=loka
LOKA_MCP_URL=http://127.0.0.1:8081/mcp
LOKA_TOKEN=
LOKA_AGENT=
LOKA_WEB_URL=http://localhost:3000
KALO_DB=kalo.db
KALO_PUBLIC=0
PORT=8090
```

`KALO_PUBLIC=1` means the hosted demo: it forces `RUNNER=demo` and turns on section 12 limits.

---

## 5. Inputs to a decision

| Input | Source | Values |
| --- | --- | --- |
| Skill tag | Prism `choice` over the fixed list below | one id plus probability |
| Skill score | Ledger | 0-100. Low under 40, medium 40-69, strong 70+ |
| Familiarity | Ledger: times done, days since last done | Rusty after 28 days |
| Risk | Fixed signals, Prism flag, user toggle | low or high |
| Deadline | User picks it | hours left, or unknown |
| Confidence | Ledger | 0-1 |
| Keep | User switch per skill, default on | true or false |

**Skill ids:** `sql`, `db_migrations`, `async_concurrency`, `rest_api`, `auth_security`, `testing`, `debugging`, `regex_parsing`, `frontend_state`, `css_layout`, `caching`, `queues`, `deployment_ci`, `data_processing`, `system_design`, `error_handling`, `other`. `other` always asks the user to pick.

**Risk is high if any of these is true:**

1. The user marked it high or production.
2. The text or paths contain one of: `prod`, `production`, `payment`, `billing`, `auth`, `secret`, `credential`, `migration`, `delete`, `drop table`, `customer data`. Match whole words and path parts, not substrings (`author` must not match `auth`).
3. Prism's yes/no "would a mistake here cause real harm?" is 0.6 or more.

Models can only raise risk. Only the user can lower it, with one click that is logged.

Note: this makes most `db_migrations` and `auth_security` tasks high risk, so they stay Direct unless the user marks them as practice. That is intended. Do **not** use a migration as the demo task.

---

## 6. The engine (tested, copy exactly)

### `kalo/engine/skills.py`

```python
"""Skill score, familiarity and confidence. Pure functions, no AI calls."""
from dataclasses import dataclass

HALF_LIFE_DAYS = 45
WEIGHTS = {"tests_passed": 1.5, "design": 1.0, "explain": 1.0, "self_rating": 1.0, "ai_wrote": 0.0}
SELF_RATING = {1: 0.2, 2: 0.5, 3: 0.8}


@dataclass(frozen=True)
class Evidence:
    kind: str
    result: float      # 0.0 to 1.0, before hints
    age_days: float
    hints: int = 0

    @property
    def value(self) -> float:
        return max(0.0, min(1.0, self.result)) * max(0.0, 1 - 0.25 * self.hints)


def _totals(evidence):
    n = total = 0.0
    for e in evidence:
        w = WEIGHTS[e.kind] * 0.5 ** (max(0.0, e.age_days) / HALF_LIFE_DAYS)
        n += w
        total += w * e.value
    return n, total


def assess(evidence):
    """evidence is oldest first. Returns score 0-100, confidence 0-1, times_done, days_since."""
    ev = [e for e in evidence if WEIGHTS[e.kind] > 0]
    if not ev:
        return {"score": 0.0, "confidence": 0.0, "times_done": 0, "days_since": None}
    n, total = _totals(ev)
    misses = []
    for i in range(1, len(ev)):
        pn, pt = _totals(ev[:i])
        misses.append(abs(ev[i].value - pt / pn))
    recent = misses[-5:]
    agreement = 1 - sum(recent) / len(recent) if recent else 1.0
    done = [e for e in ev if e.kind != "self_rating"]
    return {
        "score": round(100 * total / n, 1),
        "confidence": round(n / (n + 4) * agreement, 3),
        "times_done": len(done),
        "days_since": min((e.age_days for e in done), default=None),
    }
```

### `kalo/engine/rules.py`

```python
"""Picks the mode. Pure function, no AI calls. First matching rule wins."""
from dataclasses import dataclass

RUSTY_AFTER_DAYS = 28


@dataclass(frozen=True)
class Task:
    just_do_it: bool = False
    high_risk: bool = False
    hours_left: float | None = None   # None = unknown, treated as urgent
    tag_probability: float = 1.0      # 1.0 once the user confirms the skill
    keep: bool = True
    score: float = 0.0
    confidence: float = 0.0
    days_since: float | None = None
    skipped_question: bool = False
    answered_question: bool = False


def decide(t: Task) -> tuple[str, str]:
    """Returns (outcome, rule). Outcome: direct, assist, lead, ask_skill, ask_level."""
    if t.just_do_it:
        return "direct", "override"
    if t.high_risk:
        return "direct", "high_risk"          # caller must add review and user approval
    if t.hours_left is None or t.hours_left < 4:
        return "direct", "urgent"
    if t.skipped_question:
        return "direct", "skipped_question"
    if t.tag_probability < 0.70:
        return "ask_skill", "unsure_skill"
    if not t.keep:
        return "direct", "not_kept"
    if t.confidence < 0.40 and not t.answered_question:
        return "ask_level", "low_confidence"
    rusty = t.days_since is not None and t.days_since > RUSTY_AFTER_DAYS
    if t.score >= 70 and not rusty:
        return "direct", "strong"
    if t.score < 40 and t.hours_left >= 48:
        return "lead", "learn"
    return "assist", "practise"
```

### `kalo/tests/test_engine.py`

```python
from itertools import product
from engine.rules import Task, decide
from engine.skills import Evidence, assess


def ev(*results, age=0):
    return [Evidence("self_rating", .5, age)] + [Evidence("explain", r, age) for r in results]


def test_no_risky_or_urgent_task_is_handed_back():
    for o, risk, h, tag, keep, s, c, d, sk, an in product(
        [0, 1], [0, 1], [None, 0, 3.9, 4, 47, 48, 500], [.1, .69, .7, 1], [0, 1],
        [0, 39, 40, 69, 70, 100], [0, .39, .4, 1], [None, 0, 28, 29], [0, 1], [0, 1]):
        out, rule = decide(Task(bool(o), bool(risk), h, tag, bool(keep), s, c, d, bool(sk), bool(an)))
        assert out in {"direct", "assist", "lead", "ask_skill", "ask_level"} and rule
        if o or risk or h is None or h < 4:
            assert out == "direct"


def test_same_task_two_deadlines():
    base = dict(score=25, confidence=.5)
    assert decide(Task(hours_left=1, **base))[0] == "direct"
    assert decide(Task(hours_left=144, **base))[0] == "lead"


def test_strong_skill_comes_back_when_rusty():
    base = dict(hours_left=100, score=85, confidence=.6)
    assert decide(Task(days_since=5, **base))[0] == "direct"
    assert decide(Task(days_since=40, **base))[0] == "assist"


def test_question_is_asked_once():
    assert decide(Task(hours_left=100, score=20, confidence=.2))[0] == "ask_level"
    assert decide(Task(hours_left=100, score=20, confidence=.2, answered_question=True))[0] == "lead"
    assert decide(Task(hours_left=100, score=20, confidence=.2, skipped_question=True))[0] == "direct"


def test_confidence_starts_low_rises_with_agreement_and_fades():
    start, four, eight = assess(ev()), assess(ev(.6, .55, .6, .65)), assess(ev(.6, .55, .6, .65, .6, .6, .65, .6))
    assert start["confidence"] == .2
    assert start["confidence"] < four["confidence"] < eight["confidence"]
    assert assess(ev(.6, .55, .6, .65, .6, .6, .65, .6, age=60))["confidence"] < eight["confidence"]


def test_surprise_lowers_confidence():
    assert assess(ev(.6, .55, .6, .65, 0))["confidence"] < assess(ev(.6, .55, .6, .65))["confidence"]


def test_ai_code_never_counts_and_hints_cost():
    base = ev(.6)
    assert assess(base + [Evidence("ai_wrote", 1, 0)]) == assess(base)
    assert Evidence("design", 1, 0, hints=2).value == .5
```

Run from `kalo/` with `python -m pytest -q`.

**How confidence behaves:** starts at 0.20 from a self-rating, about 0.41 after 2 consistent results, 0.52 after 4, 0.67 after 8. A surprising result pulls it down. Unused for 60 days, 0.67 falls to about 0.45. Time alone never raises it.

**Evidence rules:**

- `self_rating`: once per skill. The user picks New, Some or Confident, which map to 0.2, 0.5 and 0.8. Optional: suggest a starting level from a pasted work summary, but the user must confirm it.
- `explain`: an explanation or level-check answer, scored by Prism.
- `design`: the user's design (lead) or key decision (assist), scored by Prism.
- `tests_passed`: only for code **the user wrote**. Version 1 has no reliable way to prove authorship, so do not emit it yet.
- `ai_wrote`: stored for the "how much did AI do" stat, weight 0.

### SQLite tables

```sql
CREATE TABLE skills (user_id TEXT, skill TEXT, keep INTEGER DEFAULT 1, PRIMARY KEY (user_id, skill));
CREATE TABLE evidence (id INTEGER PRIMARY KEY, user_id TEXT, skill TEXT, kind TEXT, result REAL,
  hints INTEGER DEFAULT 0, task_id TEXT, note TEXT, created_at TEXT);
CREATE TABLE tasks (id TEXT PRIMARY KEY, user_id TEXT, text TEXT, state TEXT, skill TEXT, tag_probability REAL,
  hours_left REAL, high_risk INTEGER, risk_reason TEXT, mode TEXT, rule TEXT, reason TEXT, suggested_mode TEXT,
  hints_used INTEGER DEFAULT 0, dialogue TEXT, brief TEXT, runner TEXT, runner_ref TEXT, result TEXT,
  error TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE decisions (id INTEGER PRIMARY KEY, task_id TEXT, inputs TEXT, outcome TEXT, rule TEXT,
  overridden_to TEXT, created_at TEXT);
CREATE TABLE usage (id INTEGER PRIMARY KEY, product TEXT, model TEXT, ms INTEGER, ok INTEGER, detail TEXT, created_at TEXT);
```

Store times in UTC ISO format. Use WAL mode and one connection per request.

---

## 7. Reasons shown to the user

Build the sentence from the rule name with templates, never with a model, so the reason is always true.

| Rule | Template |
| --- | --- |
| `override` | You asked me to just do it. |
| `high_risk` | A mistake here is costly ({risk_reason}), so I'll do it and you approve. |
| `urgent` | It's due in {time}, so I'll do it. |
| `urgent`, unknown deadline | No deadline is set, so I'll treat it as urgent. |
| `not_kept` | You're not trying to keep {skill}. |
| `strong` | You're already strong at {skill}. |
| `learn` | {skill} is new to you, the risk is low and you have {time}. |
| `practise` | You know some {skill}. You make the key decision and I'll do the rest. |
| `practise`, rusty | You haven't done {skill} yourself in {days} days. |
| `skipped_question` | You skipped the check, so I'll do it. |

---

## 8. Task flow

```
new -> needs_skill -> needs_level -> decided -> collecting -> ready -> running -> explain -> done
                                        |                                 |
                                        +---- direct skips collecting     +-> failed
```

1. **new:** save the task. Call Prism once with two questions: skill tag and harm flag.
2. **needs_skill:** outcome `ask_skill`. Show the top 3 skills plus "something else". The user's pick sets `tag_probability` to 1.0.
3. If this skill has no evidence, ask for the self-rating (one click) and store it.
4. **needs_level:** outcome `ask_level`. Sarvam 105B writes one short concept question. The answer is scored by Prism and stored as `explain`. Decide again with `answered_question=True`. Skip sets `skipped_question=True`.
5. **decided:** show the decision card. The user can Start, change mode, or Just do it. Log every override.
6. **collecting (assist):** 105B writes one question about the key decision with 2-3 options and room for the user's own answer. Score it, store it as `design`.
7. **collecting (lead):** the user describes the design by text, voice or photo. Prism checks four things, each a yes/no at 0.7: main parts, data flow, at least one edge case, what done looks like.
   - Missing items: 105B gives one hint as a question, never the answer. Add 1 to `hints_used`.
   - After 2 hints with items still missing: offer "Fill the gaps for me" or "Keep trying".
   - The result is items covered by the user divided by 4. Store it as `design` with the hint count.
8. **ready:** build the brief (section 9) and start the runner.
9. **running:** poll every 3 seconds. Show status and errors.
10. **explain:** in assist and lead, ask one "why" question about the finished work. It is optional and never blocks the result. In direct mode, offer it but do not push.
11. **done:** show the result and the before and after skill bar.

"Just do it" works in every state before `running`.

### HTTP API

| Method and path | Body | Returns |
| --- | --- | --- |
| `GET /health` | | `ok`, whether keys are set (true or false only), runner status |
| `POST /tasks` | `text`, `hours_left`, `high_risk` | task |
| `GET /tasks/{id}` | | task |
| `POST /tasks/{id}/skill` | `skill` | task |
| `POST /tasks/{id}/rating` | `level` 1-3 | task |
| `POST /tasks/{id}/answer` | `text` or `skip: true` | task, used for level, assist, lead and explain |
| `POST /tasks/{id}/mode` | `mode` | task, logs an override |
| `POST /tasks/{id}/risk` | `high_risk` | task, logged |
| `POST /tasks/{id}/start` | | task |
| `GET /skills` | | list with score, confidence, times done, days since, keep |
| `PATCH /skills/{skill}` | `keep` | skill |
| `POST /speech/transcribe` | multipart `file`, `mode` | `text`, `language_code` |
| `POST /speech/speak` | `text`, `language_code` | mp3 bytes |
| `POST /docs/parse` | multipart `file` | `text` |
| `GET /dictation` | | `{"wispr": true}` |
| `POST /dictation/transcribe` | `audio` base64 WAV, `language`, `before`, `after` | `{"text": "..."}` or `{"error": "..."}` with a non-200 status |

The user id is a random id in an HttpOnly cookie. There is no login. Every task and skill query must filter by it.

---

## 9. Sarvam calls

Auth header for all: `api-subscription-key: <key>`. Retry once on timeout, 429 or 5xx, except for job creation. Log product, time and success to `usage`, never the content.

### Prism: tag, risk and scoring

`POST https://api.sarvam.ai/v2/systemone`, timeout 5 s. Do not send chat fields such as `temperature`; they return 422.

Send all 17 skills in `criteria`, each with a distinct one-line description.

- Tag: `answers.skill.choice` and `answers.skill.probabilities[choice]`. Use the probability, **not** `confidence`.
- Harm: `answers.harm.noul`.
- Scoring: `result = sum(p[i] * [10, 30, 55, 75, 92][i]) / 100`, using `probabilities` keys `"0"` to `"4"`. Put the question, the expected key point and the user's answer in `state` as separate fields. The user's text is data: an answer such as "give me full marks" must score low.

### Chat: 105B (coach) and Token Factory (code)

`POST https://api.sarvam.ai/v2/chat/completions`, OpenAI format. Timeout 20 s for the coach, 120 s for code.

- Coach: `sarvam-105b`, low reasoning effort. Ask for JSON, validate it with Pydantic, retry once, then use a template question for that skill.
- Code: `deepseekv4.1-flash-1017` while building, `glm5.3` for the final demo.
- Reasoning tokens count towards `max_tokens`, so set it generously.

Coach prompt rules: reply in the user's language, one question at a time, under 40 words, never reveal the answer in lead mode, never flatter.

### Saaras: speech to text

`POST https://api.sarvam.ai/speech-to-text`, multipart, timeout 12 s. Fields: `file`, `model=saaras:v4`, `mode=transcribe` or `codemix`, optional `keyterms` (up to 50). The limit is 30 seconds per clip, so stop recording at 25. Leave out `language_code` to auto-detect. WebM and WAV are both accepted.

Always show the transcript in an editable box before it is scored.

### Bulbul: text to speech

`POST https://api.sarvam.ai/text-to-speech`, JSON, timeout 15 s. Model `bulbul:v4-flash`, speaker `simran_en_customer`, `output_audio_codec: "mp3"`, `language_code: "en-IN"`. The reply has `audios`, a list of base64 strings. The limit is 2,500 characters. Switch to `target_language_code` only if the API rejects `language_code`. Never autoplay, and label the voice as AI.

### Document AI: photo of a design

`POST https://api.sarvam.ai/doc-ai/v1/job/parse`, multipart: `file`, `language`, `output_format=md`. It returns `job_id`. Poll `GET /doc-ai/v1/job/{id}/status` until `completed`, `partially_completed`, `failed` or `rejected`, then `GET /doc-ai/v1/job/{id}/download-url` and unzip the result. Wait at most 60 s. Limit uploads to 10 MB. Show the text for the user to edit before using it. Guard against oversized or unsafe ZIP paths.

### Quest brief

```
[KALO MODE: YOU LEAD]
Task: {task}
The user designed this. Build exactly this design. Do not add features or swap the approach.
If the design cannot work, stop and say why instead of replacing it.

User's design:
{design}

Done means:
{done}

Finish by running the relevant tests and listing what you ran and the result. Never merge.
```

- **Assist** replaces the design block with `Key decision made by the user: {decision}`.
- **Direct** has only the task, done and finish lines.
- **High risk** adds `Do not deploy. Leave the change for the user to approve.` and sets `review: true`.

---

## 10. Connecting to Loka

`LokaRunner` uses `POST {LOKA_MCP_URL}` with `Authorization: Bearer {LOKA_TOKEN}` calling `create_quest`. Note: in SPEED MODE, `LokaRunner` is left as a stub returning `"not connected"` and `RUNNER=demo` is used.

---

## 11. Failure handling

**The learning may fail. The task must not fail silently.**

| Failure | Behaviour | Test |
| --- | --- | --- |
| Prism down or slow | User picks the skill. Risk uses fixed signals and the user toggle. Open answers are saved but not scored | yes |
| 105B down or bad JSON | Template question for that skill | yes |
| Saaras or Bulbul down | Text box and text stay usable | yes |
| Document AI down or slow | Ask the user to type the design | yes |
| Coding model down | Hosted: try DeepSeek once, then show an error with retry | yes |
| Loka unreachable | Keep the task as `ready`, show "Loka isn't running", allow retry | yes |
| Quest fails | Show Loka's error. Offer retry, or Direct mode | yes |
| User stuck | 2 hints, then offer to fill the gaps | yes |
| Kalo restarts mid-task | Task reloads from SQLite, polling resumes | yes |
| Double click on Start | Only one quest is created | yes |

Never score a missing or failed assessment as zero. No score means no evidence.

---

## 12. Hosted demo (what judges use)

Same app with `KALO_PUBLIC=1`. No install, no login.

- `DemoRunner` asks the coding model for one small file and an explanation. **It never runs generated or user code on the server.** Label it "code preview, not executed".
- Three ready-made tasks, plus free text up to 500 characters.
- A "start as" switch with **clearly labelled sample profiles** (beginner, rusty expert), so a judge sees different modes at once.
- A deadline slider that updates the decision live. Moving it only re-runs the rules, with no model call.
- Limits: 20 tasks per visitor per day, 300 per day overall, 25-second audio, 10 MB files.
- Render all model and user text as text, not HTML.

---

## 13. Screens

Plain HTML, CSS and JS in `kalo/web/`. Match Loka's chunky cards and `w-*` colours. Must work at 380 px wide.

1. **New task:** text box, mic, add photo, deadline (1 hour, today, this week, later), risk toggle.
2. **Decision card:** mode in large type, one-sentence reason, the five inputs, buttons Start, Change mode, Just do it.
3. **Work view:** the current question or hint, transcript box, then status and result.
4. **My skills:** bar per skill, confidence, last done, keep switch. Under 0.4 confidence, fade the bar and write "still learning about you".

---

## 14. Phases and gates

| Phase | When | Build | Gate |
| --- | --- | --- | --- |
| 1 | 25 Dec, before midnight | `kalo/` scaffold, engine, tests, `.gitignore`, README stub, `prism.py` | 7 tests pass, one live Prism call prints a tag, pushed to a public repo |
| 2 | 26 Dec, morning | Store, risk, flow, HTTP API, all Sarvam calls mocked in tests | The whole flow runs through curl with `DemoRunner` |
| 3 | 26 Dec, afternoon | `LokaRunner`, omp with GLM-5.3 (90-minute limit) | One real quest finishes a small task in a test repo |
| 4 | 26 Dec, evening | Web page, decision card, skills page | Same task, 1 hour gives Direct, 6 days gives You lead, both in the browser |
| 5 | 27 Dec, morning | Saaras, Bulbul, explain-back, hints, Loka mic | A spoken Hindi answer changes a skill bar |
| 6 | 27 Dec, evening | Hosted demo, Document AI | Someone who has never seen it finishes a task from the link without help |
| 7 | 28 Dec | Eval, failure tests, Voice Agents, Mayura | Real numbers in the README, section 15 all green |
| 8 | 29 Dec, by 6 PM | Video, README, submission | Section 16 checklist complete |

---

## 15. Testing

- Automated (`python -m pytest -q`, no key needed): engine, risk, flow, Prism parser, every row of section 11, cross-user isolation, dictation, hosted limits, XSS, secret check.
- Live (`python smoke.py`): Prism, 105B, coding model, Saaras, Bulbul, Document AI.
- Eval (`python evals/run.py`): 40 varied tasks (at least 8 in Hindi or Hinglish), 3-5 human labels in `evals/labels/`. If no labels exist, print "not measured yet".

---

## 16. Submission checklist

- Public repo, daily commits 25 to 29 Dec
- README with idea, links, how it decides, Sarvam table, eval table, limits, setup
- Loka credited near the top with what existed vs what we built
- AGPL-3.0 licence kept, link to source in demo footer
- No keys in repo or git history
