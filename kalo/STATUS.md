# Kalo Build Status

Target repo: `https://github.com/Kedar154/Sarvam-year-end-2026`
Branch: `parth` only

## Checkpoint: 2026-12-25 22:22 IST (All 8 review fixes done & pushed)

### Done
- Batch A (`90097b8`): Fix 1 (`POST /tasks/{id}/deadline`, slider/`Start`/`Change mode` sync, removed `"Start new task with this deadline"`) & Fix 2 (`awaiting_approval`, `POST /tasks/{id}/approve`, Reject preserves result, high-risk mode-switch confirmation).
- Batch B (`29566aa`): Fix 3 (expanded fixed risk rules) & Fix 4 (per-task skill weight cap `<= 1.0`, distinct-task `times_done`, all 7 original `test_engine.py` tests pass).
- Batch C (`e6b3929`): Fix 5 (Assist suggested option adds no evidence; optional `"Why this one?"` scores only reason) & Fix 6 (stuck demo task > 3 min times out on read and on startup).
- Batch D (this commit):
  - Review **Fix 7 (My skills & UI polish)**: `has_evidence` flag on skill objects; unrated skills display `"Not rated yet"` (never `0/100`); used skills shown first, unused collapsed in `<details class="unused-skills-group">`; confidence displayed as `Low` / `Medium` / `High`; removed `"rule: ..."` badges from UI.
  - Review **Fix 8 (Before hosting)**: public-mode daily rate limits on `/speech/*`, `/dictation/transcribe`, and `/docs/parse`; `Secure` flag on `kalo_uid` cookie over HTTPS/`X-Forwarded-Proto: https`; security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`); reject `NaN`/`Infinity`/negative deadlines with clean `422` JSON (no 500 serialization error).
  - Updated `DROP_TABLE_RE` to match `drop_table` with underscores and updated legacy delete assertion in `tests/test_flow.py`.

### In progress
- Real browser verification of Fixes 1, 2, 5, and 7 on `http://127.0.0.1:8090` (`KALO_MOCK=1`).

### Blocked
- Live Sarvam API check pending inspection of `kalo/.env`.

### Test results
- `kalo/.venv/Scripts/python.exe -m pytest -q`: **70 passed, 1 warning (Starlette httpx deprecation) in 18.91s**.
- `kalo/.venv/Scripts/python.exe evals/run.py`: **40 tasks, 16 skills, 14 Hindi/Hinglish, `unsafe_handbacks`: `engine.rules.decide = 0`, `always_assist = 11`**. Human labels: `not measured yet`.
- `node --check web/app.js`: `WEB_JS_OK`.

### Cuts
- None. On track well ahead of 23:15 IST.
