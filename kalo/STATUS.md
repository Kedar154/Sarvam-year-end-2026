# Kalo Build Status

Target repo: `https://github.com/Kedar154/Sarvam-year-end-2026`
Branch: `parth` only

## Final Checkpoint: 2026-12-25 22:25 IST (All 8 review fixes verified)

### Done
- Batch A (`90097b8`): Fix 1 (`POST /tasks/{id}/deadline`, slider/`Start`/`Change mode` sync, removed `"Start new task with this deadline"`) & Fix 2 (`awaiting_approval`, `POST /tasks/{id}/approve`, Reject preserves result, high-risk mode-switch confirmation).
- Batch B (`29566aa`): Fix 3 (expanded whole-word/contextual fixed risk rules; `"Delete unused CSS"` low risk; `drop table`, `truncate`, `rm -rf`, `stripe`, `checkout`, `refund`, `password`, `permission`, contextual `delete` high risk) & Fix 4 (per-task skill weight cap `<= 1.0`, distinct-task `times_done`, all 7 original `test_engine.py` tests pass).
- Batch C (`e6b3929`): Fix 5 (`Assist` suggested option adds no evidence; optional `"Why this one?"` scores only reason) & Fix 6 (stuck demo task > 3 min times out to `failed` on read and on startup).
- Batch D (`c428947`): Fix 7 (`has_evidence`, `Not rated yet`, collapsed unused skills, `Low`/`Medium`/`High` confidence bands, removed `rule:` badges) & Fix 8 (public-mode rate limits on `/speech/*`, `/dictation/transcribe`, `/docs/parse`; `Secure` cookie on HTTPS; security headers/CSP; reject `NaN`/`Infinity`/negative deadlines with 422 JSON).
- Real browser verification (`http://127.0.0.1:8090`, `KALO_MOCK=1`): **all checks passed**, 0 console errors, 0 CSP violations (`Public demo` pill hidden when `KALO_PUBLIC=0`).
- Updated root `README.md` and `kalo/README.md` with final verified status.

### In progress
- None.

### Blocked
- Live Sarvam API smoke test (`smoke.py`) and live Prism nonsense check: **live calls not tested** (`C:\dev\Sarvam-year-end-2026\kalo\.env` does not exist / `SARVAM_API_KEY` not set).

### Test results
- `kalo/.venv/Scripts/python.exe -m pytest -q`: **70 passed, 1 warning (Starlette httpx deprecation) in 18.91s**.
- `kalo/.venv/Scripts/python.exe evals/run.py`: **40 tasks, 16 skills, 14 Hindi/Hinglish, `unsafe_handbacks`: `engine.rules.decide = 0`, `always_assist = 11`**. Human labels: `not measured yet`.
- `node --check web/app.js`: `WEB_JS_OK`.
- Browser QA (`KALO_MOCK=1`): Fixes 1, 2, 5, and 7 **PASS**, 0 console/CSP errors.
- Live Sarvam API calls: **live calls not tested**.

### Cuts and skipped scope
- Optional voice and photo upload remain implemented with fail-soft fallbacks and mocked tests.
- Skipped per override: Phase 3 (`LokaRunner` stubbed as `not_connected`), Loka frontend edits, Voice Agents, Mayura, Dictate, Cowork, deployment, human eval.
