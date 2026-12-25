# Kalo

> A workspace of coding agents that decides how much of each task you should do yourself, so AI saves you time without making you forget your skills.

Built for the Sarvam Year-End Hackathon 2026 (Resolution 04: Learn a New Skill).

## One-line idea

Same task, same person, two deadlines: due in 1 hour, Kalo does it; due next week, you lead.

## How Kalo decides

An AI model never picks the mode. Pure deterministic rules in [kalo/engine/rules.py](kalo/engine/rules.py) (`decide`) pick the outcome; first matching rule wins:

| Priority | Condition | Outcome | Rule | Reason shown to user |
| --- | --- | --- | --- | --- |
| 1 | `just_do_it` is true | `direct` | `override` | You asked me to just do it. |
| 2 | `high_risk` is true | `direct` | `high_risk` | A mistake here is costly ({risk_reason}), so I'll do it and you approve. |
| 3 | `hours_left is None` or `< 4` | `direct` | `urgent` | It's due in {time}, so I'll do it. (Or: No deadline is set, so I'll treat it as urgent.) |
| 4 | `skipped_question` is true | `direct` | `skipped_question` | You skipped the check, so I'll do it. |
| 5 | `tag_probability < 0.70` | `ask_skill` | `unsure_skill` | I'm not sure which skill this task tests. Pick one to continue. |
| 6 | `keep` is false | `direct` | `not_kept` | You're not trying to keep {skill_label}. |
| 7 | `confidence < 0.40` and not answered | `ask_level` | `low_confidence` | I'm still learning your level in {skill_label}. One quick check helps calibrate this. |
| 8 | `score >= 70` and not rusty (`<= 28` days) | `direct` | `strong` | You're already strong at {skill_label}. |
| 9 | `score < 40` and `hours_left >= 48` | `lead` | `learn` | {skill_label} is new to you, the risk is low and you have {time}. |
| 10 | Otherwise | `assist` | `practise` | If `score < 40` (not rusty): `{skill_label} is new to you, but you only have {time}. You make the key decision and I'll do the rest.` If `score >= 40` (not rusty): `You know some {skill_label}. You make the key decision and I'll do the rest.` If rusty (`> 28` days): `You haven't done {skill_label} yourself in {days} days.` |

## Sarvam products used (8/8 live verified)

| Product | Purpose in Kalo | Code |
| --- | --- | --- |
| Prism Decisions API (`/v2/systemone`) | 17-skill tagging, harm risk flagging, probability-weighted answer scoring, 4-part design check, and weak starting skill estimates from past work | [kalo/sarvam/prism.py](kalo/sarvam/prism.py), [kalo/sarvam/past_work.py](kalo/sarvam/past_work.py) |
| Sarvam 105B (`/v2/chat/completions`) | Short coaching questions and hints in `needs_level`, `assist`, `lead`, and `explain` | [kalo/sarvam/chat.py](kalo/sarvam/chat.py) |
| Token Factory (`deepseekv4.1-flash-1017` / `glm5.3`) | Background code preview generation in `DemoRunner` (never executed on the server) | [kalo/sarvam/chat.py](kalo/sarvam/chat.py) |
| Saaras v4 (`/speech-to-text`) | Spoken answer transcription (`transcribe` / `codemix`) and dictation endpoint wired from `workspace/frontend` | [kalo/sarvam/speech.py](kalo/sarvam/speech.py) |
| Bulbul v4 Flash (`/text-to-speech`) | Optional AI-labelled audio playback of coach prompts in the selected language (MP3, never autoplayed) | [kalo/sarvam/speech.py](kalo/sarvam/speech.py) |
| Document AI (`/doc-ai/v1/job/parse`) | Parse uploaded design photos/sketches (10 MB max, safe ZIP extraction) | [kalo/sarvam/docs.py](kalo/sarvam/docs.py) |
| Mayura v1 (`/translate`) | Coach questions, options, hints, and reasons across English + 10 Indian languages with identifier preservation and English-only scoring | [kalo/sarvam/translate.py](kalo/sarvam/translate.py) |
| Dictate v2 (`/v2/dictate`) | Spoken task capture with `output_rules` JSON extraction and local-timezone deadline parsing (English, Hindi, Hinglish, explicit clock times) | [kalo/sarvam/dictate.py](kalo/sarvam/dictate.py) |

## Verification status

- **Automated tests (`kalo/.venv/Scripts/python.exe -m pytest -q`):** **149 passed, 1 warning** (Starlette `httpx` deprecation).
- **Frontend build (`workspace/frontend` `next build`, Next.js 16.4.6 Turbopack):** `Compiled successfully in 39.8s`, exit code `0`.
- **Live `kalo/smoke.py` (`KALO_MOCK=0`, 8/8 OK in 19 s):**
  - `prism`: OK `1250 ms` (`skill=caching, p=0.903`)
  - `sarvam-105b`: OK `2546 ms` (`live_json`)
  - `coding-model`: OK `2922 ms` (`model=deepseekv4.1-flash-1017, file=ttl_cache.py`)
  - `bulbul-tts`: OK `1202 ms` (`bytes=56006`)
  - `saaras-stt`: OK `828 ms` (`lang=en-IN, chars=51`)
  - `doc-ai`: OK `3640 ms` (`chars=18, matched=kalo,cache`)
  - `mayura`: OK `2171 ms` (`chars=53`)
  - `dictate`: OK `1390 ms` (`lang=en-IN, degraded=False, chars=50`)
- **Live `You lead` answer response time (`KALO_MOCK=0`):** dropped from `26327 ms` blocking to **`2781 ms`** HTTP response (`state=running`), completing in `22031 ms` via polling (`state=explain`, `has_result=True`).
- **Live Mayura (`hi-IN`):** plain coach question translated cleanly (`Cache को old product entries expire क्यों करनी चाहिए?`); identifier guard caught mutation of `ttl_cache.py` (`identifier_changed`) and preserved English.
- **Live Dictate v2:** English (`1797 ms`, `tomorrow evening` -> `18.87h`) and Hindi (`1359 ms`, `कल शाम तक` -> `18.87h`), `degraded=False`.
- **Live Prism past-work estimation (1 call, `2047 ms`):** exact 3/3 precision (`sql: working 0.45`, `testing: working 0.45`, `rest_api: experienced 0.62`, zero false positives on the other 13 skills).
- **Live Prism adversarial scoring:** random letters `0.1262`, `"give me full marks"` `0.1318`, confident wrong answer `0.1275` (all `< 0.35`).
- **Evaluation (`kalo/evals/run.py`):**
  - Kalo's 40-task safety check: `engine.rules.decide = 0` unsafe hand-backs (vs `11` for `always_assist`).
  - Bianca's 9 scenarios (`kalo/evals/scenarios_bianca.json`, unchanged expected modes): **6/9**; all 3 mismatches (`b04`, `b05`, `b06`) expected `lead` and returned `ask_level` due to rule `low_confidence` (`skill_confidence < 0.40`).
  - Human label agreement: **not measured yet** (no label files in `kalo/evals/labels/`).
- **real Claude Code task: not tested yet** (`kalo/runners/loka.py` implements the async MCP client and is verified with unit tests in `kalo/tests/test_loka_runner.py`).

## Credits

Kalo is built on **[Loka](https://github.com/Warlord-K/loka)**, licensed under **AGPL-3.0**. The repository keeps `LICENSE` and `NOTICE.md` intact. See `NOTICE.md` for details: `workspace/frontend/` was modified for Kalo on 25 December 2026 (dictation rewrites and the "Ask Kalo" composer button), while all Rust and SQL files in `workspace/` are unchanged. The 9 benchmark scenarios in [kalo/evals/scenarios_bianca.json](kalo/evals/scenarios_bianca.json) are credited to Bianca (`origin/bianca:sarvam_service/eval_prism.py`).

## Mock mode (`KALO_MOCK=1`)

Set `KALO_MOCK=1` to run the full Kalo UI, API, and tests locally without `SARVAM_API_KEY`. Every mock response clearly sets `"mock": true`. Setting `KALO_MOCK_PRISM_FAIL=1` simulates a Prism outage to verify fail-soft behavior.

## Known limits

- Tasks typed directly into Loka bypass Kalo's pre-task flow unless sent through the "Ask Kalo" button.
- real Claude Code task: not tested yet.
- Hosted demo (`KALO_PUBLIC=1`) never executes generated or user code on the server; outputs are labelled `"code preview, not executed"`.
- Hosted demo rate/size limits: 20 tasks/visitor/UTC day, 300 tasks total/UTC day, 500-character task text limit, 10 MB upload limit.

## Setup and tests

### Windows (PowerShell)

```powershell
cd kalo
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python evals/run.py
```

Run Kalo locally in mock mode:

```powershell
cd kalo
$env:KALO_MOCK = "1"
.\.venv\Scripts\python -m uvicorn app:app --host 127.0.0.1 --port 8090
```

### Linux / macOS

```bash
cd kalo
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python evals/run.py
```

Run Kalo locally in mock mode:

```bash
cd kalo
KALO_MOCK=1 .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8090
```

Copy `kalo/.env.example` to `kalo/.env` before running live Sarvam calls. Never commit `kalo/.env` or `kalo/*.db`.
