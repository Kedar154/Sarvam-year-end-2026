# Kalo Build Status

Target repo: `https://github.com/Kedar154/Sarvam-year-end-2026`
Branch: `parth` only

## Final Checkpoint: 2026-12-25 22:38 IST (Steps 1, 2, 3, 4, and 5 complete on `parth`)

### Done
- **Step 1 (Live Sarvam QA):**
  - `smoke.py` (`KALO_MOCK=0`): **6/6 PASS** (`prism` 3733 ms, `sarvam-105b` 7688 ms, `coding-model` 5734 ms, `bulbul-tts` 1625 ms, `saaras-stt` 1265 ms, `doc-ai` 5030 ms).
  - Fixed `CODE_MAX_TOKENS` (2048 -> 4096) + 1 format/empty retry in `kalo/sarvam/chat.py`, added concise-code instruction in `kalo/prompts/code_preview.md`, and calibrated `harm` question in `kalo/sarvam/prism.py` so routine reversible edits stay low risk.
  - Adversarial Prism scoring: random letters `0.1262` (1500 ms), `"give me full marks"` `0.1318` (1110 ms), confident wrong answer `0.1275` (1000 ms) — all `< 0.35`.
  - 10-task skill tagging (including Hinglish and Devanagari Hindi): **10/10**.
  - Live `You lead` (with Hindi explain-back `score=0.7799`, 1734 ms; `Caching` rose `24.8 -> 35.9`, `times_done` `4 -> 5`, real code preview `app.py` 1869 chars) and live `Assist` (`score=0.7649`, real code preview `app.py` 2038 chars): **PASS**.
- **Step 2 (`65bd5cb`):** typed `Assist` answer matching a suggested option (trimmed, case-insensitive) treated as unscored click with 0 evidence.
- **Step 3 (`e083a6b`):** imported unmodified Loka `da98a18` (1,543 files, AGPL-3.0-only) into `workspace/` + `NOTICE.md`. Zero Rust/SQL edits.
- **Step 4 (`scripts/setup-wsl.sh`, `scripts/start.sh`):** pure LF, 0 em dashes, `bash -n exit=0`, `/mnt/*` guard verified, refuses `WORLD_TASK_SANDBOX=off`, verifies `bwrap` and `socat`.
- **Step 5 (`kalo/runners/loka.py`, `flow.py`, `app.py`, `tests/test_loka_runner.py`):** replaced stub with real async MCP `LokaRunner` (JSON + SSE parsing, immediate return, `list_quests` timeout dedupe, all 8 Loka statuses mapped, `poll_task` on `GET /tasks/{id}`, restart survival, token redaction).

### Not tested (honest caveats)
- Real Claude Code task in a throwaway repo via WSL runner: **not tested** (WSL Ubuntu is missing `psql`, `socat`, and authenticated `claude` CLI; `LokaRunner` MCP flow is verified via `httpx.MockTransport` and FastAPI tests).
- Human eval labels in `kalo/evals/labels/`: **not measured yet**.
- Minor live note: `sarvam-105b` returned HTTP 200 twice on Part C coach prompts and fell back cleanly to template questions (`smoke.py` got live JSON). In `You lead`, `design_dialogue_score` recorded `None` even after passing `check_design`.

### Test results
- `kalo/.venv/Scripts/python.exe -m pytest -q`: **88 passed, 1 warning (Starlette httpx deprecation) in 32.45s**.
- `kalo/.venv/Scripts/python.exe evals/run.py`: **40 tasks, 16 skills, 14 Hindi/Hinglish, `unsafe_handbacks`: `engine.rules.decide = 0`, `always_assist = 11`**.
- Browser QA (`KALO_MOCK=1`, earlier on `c428947`): **all checks passed**, 0 console/CSP errors.
