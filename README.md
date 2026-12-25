# Kalo

> A workspace of coding agents that decides how much of each task you should do yourself, so AI saves you time without making you forget your skills.

Built for the Sarvam Year-End Hackathon 2026 (Resolution 04: Learn a New Skill).

## Credits and licence

Kalo builds on top of **[Loka](https://github.com/Warlord-K/loka)**, which is licensed under **AGPL-3.0**. This repository keeps Loka's `LICENSE` (AGPL-3.0) intact.

- **What existed (Loka):** the persistent coding agent workspace, Rust API (`api/`), runner (`agent/`), shared SQL store (`shared/`), desktop app (`desktop/`), migrations (`migrations/`), and Next.js frontend (`frontend/`) from `https://github.com/Warlord-K/loka`.
- **What we built this week (Kalo):** the `kalo/` skill layer, including the deterministic rules engine (`engine/rules.py`), skill confidence ledger (`engine/skills.py`), fixed risk detector (`engine/risk.py`), SQLite store (`engine/store.py`), task flow state machine (`flow.py`), Sarvam API wrappers (`sarvam/`), runner interface (`runners/`), FastAPI server (`app.py`), plain HTML/CSS/JS web UI (`web/`), failure and security tests (`tests/`), and eval harness (`evals/`).

## One-line idea

Same task, same person, two deadlines: due in 1 hour, Kalo does it; due next week, you lead.

## How it decides

An AI model never picks the mode. Pure deterministic rules in `kalo/engine/rules.py` (`decide`) pick the outcome; first matching rule wins:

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

## Sarvam products used

| Product | Purpose | Code |
| --- | --- | --- |
| Prism Decisions API (`/v2/systemone`) | 17-skill tagging, harm risk flagging, probability-weighted answer scoring, 4-part design completeness check | [sarvam/prism.py](kalo/sarvam/prism.py) |
| Sarvam 105B (`/v2/chat/completions`) | Short coaching questions and hints in `needs_level`, `assist`, `lead`, and `explain` | [sarvam/chat.py](kalo/sarvam/chat.py) |
| Token Factory (`deepseekv4.1-flash-1017` / `glm5.3`) | Code preview generation in `DemoRunner` (never executed on the server) | [sarvam/chat.py](kalo/sarvam/chat.py) |
| Saaras v4 (`/speech-to-text`) | Voice answer transcription and dictation endpoint (`transcribe` and `codemix`) | [sarvam/speech.py](kalo/sarvam/speech.py) |
| Bulbul v4 Flash (`/text-to-speech`) | Optional AI-labelled audio playback of coach questions (MP3, never autoplayed) | [sarvam/speech.py](kalo/sarvam/speech.py) |
| Document AI (`/doc-ai/v1/job/parse`) | Parse uploaded design photos/sketches (10 MB max, safe ZIP extraction) | [sarvam/docs.py](kalo/sarvam/docs.py) |

Live Sarvam API calls status: **ALL 6 products verified live on 25 Dec 2026** via `kalo/smoke.py` (`prism`, `sarvam-105b`, `deepseekv4.1-flash-1017`, `bulbul:v4-flash`, `saaras:v4`, `doc-ai`). See Verification status below.

## Verification status

- Automated tests (`kalo/.venv/Scripts/python.exe -m pytest -q`): **88 passed, 1 warning (Starlette httpx deprecation)**.
- Eval safety check (`kalo/.venv/Scripts/python.exe evals/run.py`): **40 tasks, 16 skills, 14 Hindi/Hinglish, `unsafe_handbacks`: `engine.rules.decide = 0`, `always_assist = 11`**.
- Browser QA (`http://127.0.0.1:8090` with `KALO_MOCK=1`): **all checks passed** with 0 console/CSP errors.
- Live `smoke.py` (`KALO_MOCK=0`): **6/6 PASS** (`prism` 3733 ms, `sarvam-105b` 7688 ms, `coding-model` 5734 ms, `bulbul-tts` 1625 ms, `saaras-stt` 1265 ms, `doc-ai` 5030 ms).
- Live Prism adversarial scoring: random letters `0.1262`, `"give me full marks"` `0.1318`, confident wrong answer `0.1275` (all `< 0.35`).
- Live 10-task skill tagging (including Hindi & Hinglish): **10/10**.
- Live `You lead` (Hindi explain-back `score=0.7799`, `Caching 24.8 -> 35.9`) and `Assist` (`score=0.7649`): **PASS**.
- Real Claude Code task in a throwaway repo via WSL runner: **not tested** (WSL Ubuntu missing `psql`, `socat`, and authenticated `claude` CLI; `LokaRunner` MCP flow verified via `tests/test_loka_runner.py`).

## Mock mode (`KALO_MOCK=1`)

Set `KALO_MOCK=1` to run the full UI, API, and tests locally without `SARVAM_API_KEY`. Every response clearly sets `"mock": true`. Setting `KALO_MOCK_PRISM_FAIL=1` (or putting `force_prism_fail` in a task text while mock mode is on) simulates a Prism outage so you can verify fail-soft behavior in the browser and tests.

## Evaluation

The eval harness lives in `kalo/evals/tasks.json` (40 varied coding tasks across all 16 non-`other` skills, including 14 Hindi/Hinglish tasks) and `kalo/evals/run.py`.

```bash
cd kalo
python evals/run.py
```

- Deterministic safety check (offline): `engine.rules.decide` produces **0 unsafe hand-backs** across all 40 tasks (vs 11 for an `always_assist` baseline).
- Human agreement and mode accuracy: **not measured yet (awaiting 3-5 human label files in `kalo/evals/labels/`)**.
- Live Prism skill-tag accuracy: **not run yet** (run `python evals/run.py --with-prism` with `SARVAM_API_KEY` set).

## Known limits

- Tasks typed directly into Loka bypass Kalo's pre-task decision flow.
- `LokaRunner` (`kalo/runners/loka.py`) implements the real async MCP client (`create_quest`, `list_quests`, `get_quest`) with restart survival; a live Claude Code task in a throwaway repo is **not tested** yet (WSL Ubuntu is missing `psql`, `socat`, and authenticated `claude` CLI).
- The hosted demo (`KALO_PUBLIC=1`) never executes generated or user code on the server; outputs are labelled `"code preview, not executed"`.
- Hosted demo rate/size limits: 20 tasks per visitor per UTC day, 300 tasks total per UTC day, 500-character task text limit, 10 MB upload limit.
- In Part C live testing, `sarvam-105b` occasionally fell back cleanly to template coach questions; `smoke.py` got live JSON on `sarvam-105b`.

## Setup and tests

### Windows (PowerShell)

```powershell
cd kalo
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python evals/run.py
```

Run the local server in mock mode:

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

Run the local server in mock mode:

```bash
cd kalo
KALO_MOCK=1 .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8090
```

Copy `kalo/.env.example` to `kalo/.env` before running any live Sarvam calls. Never commit `kalo/.env` or `kalo/*.db`.
