# Kalo Build Status

Target repo: `https://github.com/Kedar154/Sarvam-year-end-2026`
Branch: `parth` only

## Checkpoint: 2026-12-25 22:19 IST (Review Batch C: Fixes 5 & 6 done)

### Done
- Batch A (`90097b8`): Fix 1 (`POST /tasks/{id}/deadline`, slider/`Start`/`Change mode` sync) & Fix 2 (`awaiting_approval`, `POST /tasks/{id}/approve`, high-risk mode-switch confirm).
- Batch B (`29566aa`): Fix 3 (expanded fixed risk rules; `"Delete unused CSS"` low risk; `drop table`, `truncate`, `rm -rf`, `stripe`, `checkout`, `refund`, `password`, `permission`, contextual `delete` high risk) & Fix 4 (`Evidence.task_id` cap <= 1.0 per task, `times_done` counts distinct tasks).
- Review **Fix 5 (Assist options)**: selecting a suggested option records the decision with NO skill evidence; UI displays `"Why this one? (optional)"` and scores ONLY the user's own reason when provided.
- Review **Fix 6 (Stuck tasks)**: `store.fail_stale_running_demo_tasks` and `fail_task_if_stale_running` mark any demo task stuck in `running` for > 3 minutes as `failed` (with Retry button) both on startup and on `GET /tasks/{id}`.

### In progress
- Batch D: Fix 7 (My skills `Not rated yet`, collapsed unused skills, Low/Medium/High confidence, hide `rule:` labels) & Fix 8 (hosting rate limits on `/speech` and `/docs`, Secure cookie, security headers, reject NaN deadlines).

### Blocked
- Live Sarvam API calls: `SARVAM_API_KEY` not yet in `kalo/.env` (`live calls not tested`).

### Test results
- `tests/test_review_fixes.py`: **6 passed, 1 warning in 3.51s**. `node --check web/app.js`: `WEB_JS_OK`.

### Cuts
- None. Well ahead of 23:15 IST.
