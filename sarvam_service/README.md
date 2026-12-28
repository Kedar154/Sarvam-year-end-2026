# KALO x Sarvam Python Layer (Directly on Top of Rust)

A Python FastAPI layer that sits on top of the Rust backend in `workspace/`. The repository includes the Classroom frontend and Rust runtime changes used by this integration. See [QNA_PIPELINE.md](../QNA_PIPELINE.md) for the current teaching flow; the Prism-only diagrams and live results below describe earlier checks.

## Architecture

```text
KALO Frontend / Any Client (:3000)
        |
        v  (already points to port 8081!)
Python Layer — sarvam_service (:8081)
  ├── /api/world/dictation*              --> Sarvam Saaras v4 (STT)
  ├── /api/world/agents/*/messages       --> Sarvam Prism (4-factor Teaching Mode) --> forwards to Rust (:8082)
  ├── /api/world/tasks/*/room/messages   --> Sarvam Prism (4-factor Teaching Mode) --> forwards to Rust (:8082)
  ├── /api/sarvam/* & /demo              --> Teaching / Skill / Confidence / STT APIs + Demo UI
  └── Everything else (incl. SSE stream) --> Transparently forwarded straight to Rust (:8082)
        |
        v
KALO Existing Rust Backend (PORT=8082, untouched!)
```

## Repository layout

`sarvam_service/` and `workspace/` are sibling directories. Run the commands below from the repository root. Keep API credentials in the local `.env` file. The standalone application in `kalo/` uses a separate environment and does not need to run for Classroom.

## How to Run & Check Integration

### 1. Add your Sarvam API key (local only, never committed)
Copy `sarvam_service/.env.example` to `sarvam_service/.env` and paste your real `SARVAM_API_KEY`.

### 2. Start KALO's existing Rust backend on port `8082`
```bash
# macOS / Linux
cd workspace
PORT=8082 cargo run -p loka-api

# Windows PowerShell
cd workspace
$env:PORT=8082; cargo run -p loka-api
```

### 3. Start the Python layer on port `8081` from the repository root in another terminal
```bash
# macOS / Linux
bash sarvam_service/run.sh

# Windows PowerShell
powershell -ExecutionPolicy Bypass -File sarvam_service\run.ps1
```

### 4. Start the frontend

In another terminal, run `npm ci` and `npm run dev` from `workspace/frontend/`. Set `API_URL=http://127.0.0.1:8081` in that frontend's local `.env.local`. The Rust API also requires its database and app session setup from [workspace/CONTRIBUTING.md](../workspace/CONTRIBUTING.md).

### 5. Verify integration
In a new terminal inside `sarvam_service/`:
```bash
# Offline unit tests (no API key needed)
.venv/bin/python -m pytest -v          # Windows: .\.venv\Scripts\python.exe -m pytest -v

# End-to-end integration check against localhost:8081 (+ checks Rust on 8082)
.venv/bin/python verify_integration.py # Windows: .\.venv\Scripts\python.exe verify_integration.py

# Live Sarvam Prism + Saaras v4 smoke test
.venv/bin/python smoke.py              # Windows: .\.venv\Scripts\python.exe smoke.py
```

Open **http://127.0.0.1:8081/demo** to interactively test all 3 teaching modes, update the live Rust proxy context, transcribe audio with Saaras v4, and watch skill + confidence scores update.

## Live Verified Results (Sarvam Prism + Saaras v4)

Verified live against `https://api.sarvam.ai/v2/systemone` (`sarvam-prism`) and `https://api.sarvam.ai/speech-to-text` (`saaras:v4`):

- **Prism Mode Decision (`smoke.py`):** `teaching_mode` (`P=0.98`)
- **Prism Skill Score Reassessment (`smoke.py`):** `assessed_skill=67.2/100`
- **Saaras v4 STT (`smoke.py`):** HTTP 200 OK (`en-IN`)
- **9-Scenario Eval (`eval_prism.py`):** **9/9 (100% accuracy)**, avg latency `719.1 ms`

| Scenario | Expected | Rule Baseline | Sarvam Prism | P(choice) | Latency |
| --- | --- | --- | --- | --- | --- |
| Urgent prod hotfix, low skill | `direct_helping` | `direct_helping` | `direct_helping` | 0.97 | 968.9 ms |
| High skill, relaxed deadline | `direct_helping` | `direct_helping` | `direct_helping` | 0.98 | 785.1 ms |
| Tight deadline personal project | `direct_helping` | `direct_helping` | `direct_helping` | 0.85 | 826.9 ms |
| Far deadline, low skill, personal | `teaching_mode` | `teaching_mode` | `teaching_mode` | 0.98 | 750.2 ms |
| Far deadline, beginner DB indexing | `teaching_mode` | `teaching_mode` | `teaching_mode` | 0.98 | 768.8 ms |
| Far deadline, low skill auth | `teaching_mode` | `teaching_mode` | `teaching_mode` | 0.98 | 835.5 ms |
| Moderate skill, moderate slack | `partial_assist` | `partial_assist` | `partial_assist` | 0.98 | 703.1 ms |
| Moderate skill, staging API | `partial_assist` | `partial_assist` | `partial_assist` | 0.98 | 424.5 ms |
| Medium familiarity, personal app | `partial_assist` | `partial_assist` | `partial_assist` | 0.98 | 408.9 ms |

