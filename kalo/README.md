# Kalo

> A workspace of coding agents that decides how much of each task you should do yourself, so AI saves you time without making you forget your skills.

Built for the Sarvam Year-End Hackathon 2026 (Resolution 04: Learn a New Skill).

## Credits and licence

Kalo builds on top of **[Loka](https://github.com/Warlord-K/loka)**, licensed under **AGPL-3.0**. The repository keeps Loka's `LICENSE` intact.

- **What existed (Loka):** the persistent coding agent workspace, Rust API (`api/`), runner (`agent/`), shared SQL store (`shared/`), desktop app (`desktop/`), migrations (`migrations/`), and Next.js frontend (`frontend/`).
- **What we built this week (Kalo):** everything inside `kalo/`, including the deterministic rules engine, skill confidence ledger, fixed risk detector, SQLite store, task flow state machine, Sarvam API wrappers, runner interface, FastAPI server, plain HTML/CSS/JS web UI, failure/security tests, and evaluation harness.

## One-line idea

Same task, same person, two deadlines: due in 1 hour, Kalo does it; due next week, you lead.

## How it decides (`engine/rules.py`)

An AI model never picks the mode. `engine.rules.decide` evaluates these rules in order and returns the first match:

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
| 10 | Otherwise | `assist` | `practise` | You know some {skill_label}. You make the key decision and I'll do the rest. (Or rusty wording after 28 days.) |

## Sarvam products used

| Product | Role | Code |
| --- | --- | --- |
| Prism Decisions API (`/v2/systemone`) | Skill tagging (17 skills), harm risk flag, probability-weighted answer scoring, 4-part design check | [sarvam/prism.py](sarvam/prism.py) |
| Sarvam 105B (`/v2/chat/completions`) | Coaching questions and hints (low reasoning effort, template fallback on failure) | [sarvam/chat.py](sarvam/chat.py) |
| Token Factory (`deepseekv4.1-flash-1017` / `glm5.3`) | Code preview generation for `DemoRunner` (never executed) | [sarvam/chat.py](sarvam/chat.py) |
| Saaras v4 (`/speech-to-text`) | Audio transcription (`transcribe` / `codemix`) and dictation endpoint | [sarvam/speech.py](sarvam/speech.py) |
| Bulbul v4 Flash (`/text-to-speech`) | Optional MP3 readout of coach prompts (never autoplayed) | [sarvam/speech.py](sarvam/speech.py) |
| Document AI (`/doc-ai/v1/job/parse`) | Parse uploaded design sketches/photos (10 MB limit, safe ZIP extraction) | [sarvam/docs.py](sarvam/docs.py) |

Live Sarvam API calls status: **live calls not tested yet** (requires `SARVAM_API_KEY` in `kalo/.env`).

## Mock mode (`KALO_MOCK=1`)

Run Kalo end to end without any API key using `KALO_MOCK=1`. Mock outputs are deterministic and labelled with `"mock": true`. To exercise Prism failure handling, set `KALO_MOCK_PRISM_FAIL=1` or include `force_prism_fail` in a task text while `KALO_MOCK=1`.

## Evaluation

- Dataset: `evals/tasks.json` (40 varied coding tasks across all 16 non-`other` skills, including 14 Hindi/Hinglish tasks).
- Harness: `evals/run.py`.
- Offline safety check: `engine.rules.decide` yields **0 unsafe hand-backs** across all 40 tasks (vs 11 for `always_assist`).
- Human agreement and accuracy: **not measured yet (awaiting 3-5 human label files in `kalo/evals/labels/`)**.
- Live Prism skill-tag accuracy: **not run yet** (run `python evals/run.py --with-prism` with `SARVAM_API_KEY` set).

## Limits

- Tasks typed directly into Loka skip Kalo's pre-task flow.
- `LokaRunner` (`RUNNER=loka`) is stubbed as `not_connected` in SPEED MODE; `DemoRunner` (`RUNNER=demo`) is the default.
- The hosted demo (`KALO_PUBLIC=1`) never executes generated or user code on the server; code outputs are labelled `"code preview, not executed"`.
- Hosted limits: 20 tasks/visitor/UTC day, 300 tasks total/UTC day, 500-char task text, 10 MB upload.
- Live Sarvam calls status: **live calls not tested yet**.

## Setup and tests

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python evals/run.py
```

Start the server in mock mode:

```powershell
$env:KALO_MOCK = "1"
.\.venv\Scripts\python -m uvicorn app:app --host 127.0.0.1 --port 8090
```

### Linux / macOS

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q
.venv/bin/python evals/run.py
```

Start the server in mock mode:

```bash
KALO_MOCK=1 .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8090
```

Live Prism check (after adding `SARVAM_API_KEY` to `kalo/.env`, copied from `kalo/.env.example`):

```powershell
.\.venv\Scripts\python -m sarvam.prism "Add a cache in front of the product list endpoint"
```

Never commit `kalo/.env` or `kalo/*.db`. Both are listed in the repository `.gitignore`.
