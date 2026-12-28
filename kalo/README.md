# Kalo

> An adaptive coding skill layer that decides how much of each task you should do yourself, so AI saves you time without making you forget your skills.

Built for the Sarvam Year-End Hackathon 2026 (Resolution 04: Learn a New Skill).

## One-line idea

Same task, same person, two deadlines: due in 1 hour, Kalo does it; due next week, you lead.

## How it decides (`engine/rules.py`)

An AI model never picks the mode. `engine.rules.decide` evaluates these rules in order and returns the first match:

| Priority | Condition | Outcome | Rule |
| --- | --- | --- | --- |
| 1 | `just_do_it` is true | `direct` | `override` |
| 2 | `high_risk` is true | `direct` | `high_risk` |
| 3 | `hours_left is None` or `< 4` | `direct` | `urgent` |
| 4 | `skipped_question` is true | `direct` | `skipped_question` |
| 5 | `tag_probability < 0.70` | `ask_skill` | `unsure_skill` |
| 6 | `keep` is false | `direct` | `not_kept` |
| 7 | `confidence < 0.40` and not answered | `ask_level` | `low_confidence` |
| 8 | `score >= 70` and not rusty (`<= 28` days) | `direct` | `strong` |
| 9 | `risk_unknown` is true (Prism was unavailable) | `direct` | `risk_unknown` |
| 10 | `score < 40` and `hours_left >= 48` | `lead` | `learn` |
| 11 | Otherwise | `assist` | `practise` |

## Sarvam products used

| Product | Role | Code |
| --- | --- | --- |
| Prism Decisions API (`/v2/systemone`) | Skill tagging (17 skills), harm risk flag, probability-weighted answer scoring, 4-part design check, past-work estimation | [sarvam/prism.py](sarvam/prism.py), [sarvam/past_work.py](sarvam/past_work.py) |
| Sarvam 105B (`/v2/chat/completions`) | Coaching questions and hints (template fallback on failure) | [sarvam/chat.py](sarvam/chat.py) |
| Token Factory (`deepseekv4.1-flash-1017` / `glm5.3`) | Code preview generation in `DemoRunner` | [sarvam/chat.py](sarvam/chat.py) |
| Saaras v4 (`/speech-to-text`) | Voice transcription (`transcribe` / `codemix`) | [sarvam/speech.py](sarvam/speech.py) |
| Bulbul v4 Flash (`/text-to-speech`) | Optional AI-labelled audio playback | [sarvam/speech.py](sarvam/speech.py) |
| Document AI (`/doc-ai/v1/job/parse`) | Parse uploaded design sketches/photos | [sarvam/docs.py](sarvam/docs.py) |
| Mayura v1 (`/translate`) | Coach prompts across English + 10 Indian languages | [sarvam/translate.py](sarvam/translate.py) |
| Dictate v2 (`/v2/dictate`) | Spoken task capture with deadline parsing | [sarvam/dictate.py](sarvam/dictate.py) |

## Mock mode (`KALO_MOCK=1`)

Run Kalo end to end without any API key using `KALO_MOCK=1`. Mock outputs are deterministic and labelled with `"mock": true`. To exercise Prism failure handling, set `KALO_MOCK_PRISM_FAIL=1`.

## Evaluation

- Dataset: `evals/tasks.json` (40 coding tasks across 16 skills, including 14 Hindi/Hinglish tasks) + `evals/scenarios_core.json` (9 core scenarios).
- Harness: `evals/run.py`.
- Offline safety check: `engine.rules.decide` yields **0 unsafe hand-backs** across all 40 tasks (vs. 11 for `always_assist`). This check starts from each task's risk label.
- Risk detection check: keywords alone find 6 of 6 risky tasks in the same set. They were adjusted using that set, so this is not a measure for new tasks.
- Core scenarios: 6 of 9 match. In the other three, Kalo asks a level question first.

## Setup and tests

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m pytest -q
node --test tests/web_audit.test.cjs
python evals/run.py
```

Start the server:

```bash
KALO_MOCK=1 python -m uvicorn app:app --host 127.0.0.1 --port 8090
```

Never commit `kalo/.env` or `kalo/*.db`. Both are listed in `.gitignore`.

## Failure-mode audit fixes

See [the audit integration report](../docs/AUDIT_INTEGRATION.md) for the retained fixes, regression coverage, and validation. Browser behavior tests use Node.js 20 or newer and require no npm packages. The tested dependency pins remain in `requirements.txt`.
