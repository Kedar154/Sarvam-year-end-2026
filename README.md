# KALO

**Task-aware coding assistance with structured skill development.**

KALO is a skill layer for coding agents. It is designed to support software delivery while maintaining developer involvement in technical decisions. It uses task deadlines, risk indicators, learning preferences, and skill history to determine the appropriate level of assistance.

Built for the Sarvam Year-End Hackathon 2026, Resolution 04: Learn a New Skill.

The developer can delegate implementation, contribute a key decision, or define the system design before execution. Deterministic rules select the assistance mode; Sarvam services support task interpretation, coaching, speech, and assessment.

[Capabilities](#capabilities) · [Task workflow](#task-workflow) · [Architecture](#architecture) · [Selected validation results](#selected-validation-results) · [Setup and tests](#setup-and-tests)

## KALO in use

These screenshots show the app in mock mode with the sample Beginner profile. Mock answers are simulated.

### Mode decision

KALO shows the selected mode, the reason, and the five inputs behind it. Moving the deadline previews the change.

![KALO decision screen selecting You lead for a caching task due in six days](docs/screenshots/kalo-decision.png)

### You lead

The developer describes the design, and KALO marks which of the four parts are covered or missing.

![KALO design checklist with one part covered, three missing, and one hint](docs/screenshots/kalo-you-lead.png)

### Skill history

![KALO skills page with score, confidence, and last practice for each skill](docs/screenshots/kalo-skills.png)

## Capabilities

| Mode | Developer responsibility | KALO responsibility |
| --- | --- | --- |
| **Direct** | Specify the task and review the result. | Prepare implementation without preliminary learning questions. |
| **Assist** | Select or explain a key implementation decision. | Generate a task-specific question and incorporate the decision into the implementation brief. |
| **You lead** | Define the components, data flow, edge cases, and verification criteria. | Assess design completeness and instruct the coding agent to implement the specified design. |

When additional context is required, KALO requests skill confirmation or a brief calibration response. An explicit request for direct execution takes precedence over learning prompts.

Additional capabilities include:

- **Speech input:** Dictate captures task descriptions and deadlines; Saaras transcribes spoken responses into editable text.
- **Document input:** Document AI extracts content from design images and PDFs for review before submission.
- **Multilingual coaching:** Coaching text supports English and ten Indian languages, with optional AI-labelled speech playback.
- **Skill tracking:** Topic-level records distinguish estimated proficiency from confidence in the supporting evidence.
- **Past-work assessment:** Optional work summaries provide editable initial estimates with limited evidence weight.

## Task workflow

The following example uses the task **“Add a cache to the product list endpoint.”**

1. **Task submission:** Provide the task and deadline through text, speech, or an uploaded design.
2. **Skill identification:** Confirm the relevant skill when requested and complete calibration if additional evidence is required.
3. **Technical contribution:** In Assist, select an implementation decision such as cache expiry. In You lead, specify cache placement, miss handling, and verification criteria. The actual prompts depend on the task.
4. **Implementation brief:** KALO incorporates the developer's contribution and requests relevant tests. The preview runner generates code without executing it; the connected runner dispatches a coding quest.
5. **Post-task assessment:** A follow-up explanation contributes evidence to the skill history. Generated code alone does not contribute learning evidence.

For an unfamiliar, low-risk task, a one-hour deadline selects Direct. A deadline in the following week permits You lead when the skill and calibration requirements are satisfied. Deadline availability alone does not determine the outcome.

## Architecture

```mermaid
flowchart TD
    A[Task + deadline + skill history] --> B[Tag skill and check risk]
    B --> C[Deterministic rules]
    C --> D[Confirm skill or calibrate if needed]
    D --> C
    C --> E[Direct]
    C --> F[Assist: make a key decision]
    C --> G[You lead: describe the design]
    E --> H[Build the implementation brief]
    F --> H
    G --> H
    H --> I[Code preview or connected coding quest]
    I --> J[Explain-back and skill evidence]
```

**Deterministic rules select the assistance mode.** Sarvam identifies task skills, assesses responses, and generates coaching text. The policy combines these outputs with deadline information, risk indicators, developer preferences, and skill history.

## Assistance policy

The policy in [kalo/engine/rules.py](kalo/engine/rules.py) evaluates conditions in priority order. The first matching condition determines the outcome.

| Priority | Condition | Outcome | Policy rule | Rationale |
| --- | --- | --- | --- | --- |
| 1 | `just_do_it` is true | `direct` | `override` | Honor an explicit request for direct execution. |
| 2 | `high_risk` is true | `direct` | `high_risk` | Retain implementation assistance with developer review and approval. |
| 3 | `hours_left is None` or `< 4` | `direct` | `urgent` | Prioritize delivery when the deadline is imminent or unspecified. |
| 4 | `skipped_question` is true | `direct` | `skipped_question` | Continue implementation when a calibration question is skipped. |
| 5 | `tag_probability < 0.70` | `ask_skill` | `unsure_skill` | Request confirmation of the relevant skill. |
| 6 | `keep` is false | `direct` | `not_kept` | Respect the developer's learning preferences. |
| 7 | `confidence < 0.40` and not answered | `ask_level` | `low_confidence` | Collect additional calibration evidence. |
| 8 | `score >= 70` and `days_since` is absent or `<= 28` | `direct` | `strong` | Delegate work in a recently practised area of established proficiency. |
| 9 | `risk_unknown` is true | `direct` | `risk_unknown` | The risk check could not run, so retain review and approval until the developer confirms the risk. |
| 10 | `score < 40` and `hours_left >= 48` | `lead` | `learn` | Allocate design responsibility when sufficient time is available. |
| 11 | Otherwise | `assist` | `practise` | Request a key technical decision before implementation. |

## Skill history

The proficiency score estimates topic-level ability. Confidence represents the strength and consistency of the supporting evidence. These quantities are tracked separately.

The [skill ledger](kalo/engine/skills.py) combines evidence from the developer's own responses and designs. Evidence weight decreases with age and hint usage. A quick level check informs the score, but it does not count as recent practice. Contributions from a single task are capped to limit repeated counting. AI-generated code has zero learning weight, while past-work summaries provide initial context with limited weight.

Skill scores and confidence are internal estimates used to personalize assistance; they are not certifications of proficiency.

## Sarvam integrations

Eight Sarvam integrations support task capture, coaching, assessment, and content processing. Assistance policy is implemented in Python.

| Product | Purpose in KALO | Code |
| --- | --- | --- |
| Prism Decisions API (`/v2/systemone`) | 17-skill tagging, harm risk flagging, probability-weighted answer scoring, 4-part design check, and weak starting skill estimates from past work | [kalo/sarvam/prism.py](kalo/sarvam/prism.py), [kalo/sarvam/past_work.py](kalo/sarvam/past_work.py) |
| Sarvam 105B (`/v2/chat/completions`) | Short coaching questions and hints in `needs_level`, `assist`, `lead`, and `explain` | [kalo/sarvam/chat.py](kalo/sarvam/chat.py) |
| Token Factory (`deepseekv4.1-flash-1017` / `glm5.3`) | Background code preview generation in `DemoRunner` (never executed on the server) | [kalo/sarvam/chat.py](kalo/sarvam/chat.py) |
| Saaras v4 (`/speech-to-text`) | Spoken answer transcription (`transcribe` / `codemix`) and dictation endpoint | [kalo/sarvam/speech.py](kalo/sarvam/speech.py) |
| Bulbul v4 Flash (`/text-to-speech`) | Optional AI-labelled audio playback of coach prompts in the selected language (MP3, never autoplayed) | [kalo/sarvam/speech.py](kalo/sarvam/speech.py) |
| Document AI (`/doc-ai/v1/job/parse`) | Parse uploaded design photos/sketches (10 MB max, safe ZIP extraction) | [kalo/sarvam/docs.py](kalo/sarvam/docs.py) |
| Mayura v1 (`/translate`) | Coach questions, options, hints, and reasons across English + 10 Indian languages with identifier preservation and English-only scoring | [kalo/sarvam/translate.py](kalo/sarvam/translate.py) |
| Dictate v2 (`/v2/dictate`) | Spoken task capture with `output_rules` JSON extraction and local-timezone deadline parsing (English, Hindi, Hinglish, explicit clock times) | [kalo/sarvam/dictate.py](kalo/sarvam/dictate.py) |

## Selected validation results

The following results summarize recorded implementation and integration checks. Timings describe individual local runs rather than service-level guarantees.

| Check | Recorded result |
| --- | --- |
| Automated test suite | 260 tests passed. |
| Live Sarvam integration smoke check | Eight integrations completed successfully in 19 seconds. |
| Rule-based safety evaluation | No unsafe hand-backs across 40 evaluation tasks when each task's risk is already known. |
| Risk found from task text | 6 of 6 risky tasks found with no false alarms in the same 40 tasks. The keywords were adjusted using these tasks, so this does not predict accuracy on new ones. |
| Core scenarios | 6 of 9 match the expected mode. In the other three, KALO asks a level question before it hands over the lead. |
| Asynchronous You lead response | Initial HTTP response in 2.781 seconds; task result available through polling in 22.031 seconds. |
| Past-work skill identification | All three specified skills identified in a single live check. |

In the rule-based evaluation, an unsafe hand-back is any outcome other than Direct for a task marked high-risk, due in under four hours, or without a deadline. The evaluation harness is available in [kalo/evals/run.py](kalo/evals/run.py).

## Development mode

Set `KALO_MOCK=1` to run the KALO interface, API, and tests locally without `SARVAM_API_KEY`. Simulated responses include `"mock": true` to distinguish them from live service output.

## Setup and tests

Mock mode provides local access to the task workflow without API credentials. Live model calls require a Sarvam API key. The standalone web application defaults to the code-preview runner. Connected coding quests additionally require an MCP server, agent, and runner configuration from [`kalo/.env.example`](kalo/.env.example).

Run the following commands from the repository root after cloning.

### Deploying a public demo

`kalo/Dockerfile` starts KALO in public mode with daily limits. Three settings matter:

- Mount a persistent disk at `/data`. Without it, skill history is lost on every deploy.
- Set `KALO_PROXY_HOPS` to the number of proxies in front of KALO, which is `1` on most hosts. With `0` behind a proxy, all visitors share one daily limit.
- Run one instance with one worker, because running previews live in that process.

### Windows (PowerShell)

```powershell
cd kalo
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python evals/run.py
```

Run KALO locally in mock mode:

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

Run KALO locally in mock mode:

```bash
cd kalo
KALO_MOCK=1 .venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 8090
```

Copy `kalo/.env.example` to `kalo/.env` before making live Sarvam calls. Environment files and local databases must remain excluded from version control.


## Classroom and QnA integration

The repository also includes the Classroom UI in `workspace/` and the Python teaching proxy in `sarvam_service/`. This runs on frontend port 3000, proxy port 8081, and Rust API port 8082. The standalone `kalo/` app above runs on port 8090. Each application has its own configuration, dependencies, and skill storage; they do not share one teaching engine.

See [QNA_PIPELINE.md](QNA_PIPELINE.md) for Classroom setup, [MERGE_RECONCILIATION.md](MERGE_RECONCILIATION.md) for the branch reconciliation, and [docs/AUDIT_INTEGRATION.md](docs/AUDIT_INTEGRATION.md) for the subsequent audit and KALO identity integration.
