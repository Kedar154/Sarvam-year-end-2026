# Kalo Build Status

Target repo: `https://github.com/Kedar154/Sarvam-year-end-2026`
Branch: `parth` only

## Final Checkpoint: 2026-12-25 22:08 IST

### Done
- Cloned repo to `C:\dev\Sarvam-year-end-2026` (outside OneDrive) on branch `parth` only.
- Copied `kalo/`, `KALO_MASTER_HANDOFF.md`, and Loka's AGPL-3.0 `LICENSE`; configured `.gitignore` for `.env`, `*.db*`, `.venv`, `__pycache__`.
- Froze `kalo/CONTRACT.md` and built all 4 parallel workstreams (A: Backend, B: Sarvam wrappers, C: Web UI, D: Quality/Evals/README).
- Fixed Agent D review bugs (`flow.py` keeps Loka `not_connected` tasks in `ready`, `chat.py` retries `generate_code_preview` once on default DeepSeek model).
- Applied all 4 coordinator contract fixes (`e9880b6`):
  1. Stripped `prompt.expected_key_point` from every API response while keeping it server-side.
  2. Whole-word regex matching in `sarvam/prism.py` mock rules (`concurren` -> `\bconcurren(?:t|cy)\b`); confirmed `product` does not match `prod` in `engine/risk.py`.
  3. Fixed `practise` reason when `score < 40` (non-rusty): `"{skill_label} is new to you, but you only have {time}. You make the key decision and I'll do the rest."`.
  4. Added end-to-end HTTP API demo test (`beginner` profile + `"Add a cache to the product list endpoint"`: `1h -> direct`, `24h -> assist`, `144h -> lead`).
- Completed real browser verification on `http://127.0.0.1:8090` with `KALO_MOCK=1`: **8/8 checks passed**, 0 console errors, 380px responsive layout clean, all 4 screens captured.
- Fixed CSS `[hidden] { display: none !important; }` in `kalo/web/style.css` so the `Public demo` pill stays hidden when `KALO_PUBLIC=0` (caught by visual screenshot inspection).
- Updated root `README.md` and `kalo/README.md` with accurate results and credits.

### In progress
- None. All planned SPEED MODE work for `parth` is complete.

### Blocked
- Live Sarvam API smoke test (`smoke.py`): **live calls not tested** because `C:\dev\Sarvam-year-end-2026\kalo\.env` does not exist / `SARVAM_API_KEY` is not present.

### Test results
- `kalo/.venv/Scripts/python.exe -m pytest -q`: **62 passed, 1 warning (Starlette httpx deprecation)**.
- `kalo/.venv/Scripts/python.exe evals/run.py`: **40 tasks, 16 skills, 14 Hindi/Hinglish, `unsafe_handbacks`: `engine.rules.decide = 0`, `always_assist = 11`**. Human labels: `not measured yet (no label files found in evals/labels/)`.
- `node --check web/app.js`: `WEB_JS_OK`.
- Browser QA (`KALO_MOCK=1`): **8/8 PASS**, 0 console errors.
- Live Sarvam API calls: **live calls not tested**.

### Cuts and skipped scope
- Optional voice and photo upload were **not cut**; both are implemented with fail-soft fallbacks and mocked unit tests.
- Skipped per override: Phase 3 (`LokaRunner` stubbed as `not_connected`), Loka frontend edits, Voice Agents, Mayura, Dictate, Cowork, deployment, human eval.
- Never pushed to `main` (after initial pre-override Phase 1/CONTRACT push) or `godofwar1007/loka`; never touched `origin/bianca`.
