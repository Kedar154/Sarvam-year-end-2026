# Kalo Build Status

Target repo: `https://github.com/Kedar154/Sarvam-year-end-2026`
Branch: `parth` only

## Checkpoint: 2026-12-25 22:17 IST (Review Batch B: Fixes 3 & 4 done)

### Done
- Batch A (`90097b8`): Fix 1 (`POST /tasks/{id}/deadline`, slider/`Start`/`Change mode` sync) & Fix 2 (`awaiting_approval`, `POST /tasks/{id}/approve`, high-risk mode-switch confirm).
- Review **Fix 3 (Fixed risk rules)**: `engine/risk.py` catches `drop` + `table`, `truncate`, `rm -rf`, `stripe`, `checkout`, `refund`, `password`, `permission`, and contextual `delete` (only when targeting data/users/accounts/files/databases/tables/etc.). `"Delete unused CSS"` is low risk; `"Drop the users table"`, `"Update Stripe checkout amount"`, `"rm -rf old logs on server"` are high risk even when Prism is down. Mock `prism.py` delegates to `engine.risk.detect_risk_signal`.
- Review **Fix 4 (Skill inflation)**: added `task_id: str | None = None` to `Evidence` in `engine/skills.py`; capped total non-`self_rating` base weight per task at `1.0`; `times_done` counts distinct tasks instead of evidence rows; updated `engine/store.py` to select and pass `task_id`. All 7 original `test_engine.py` tests still pass.

### In progress
- Batch C: Fix 5 (Assist option without reason adds no evidence) & Fix 6 (stuck demo task 3-min timeout).
- Batch D: Fix 7 (My skills `Not rated yet`, collapsed unused skills, Low/Medium/High confidence, hide `rule:` labels) & Fix 8 (hosting rate limits, security headers, Secure cookie, reject NaN deadlines).

### Blocked
- Live Sarvam API calls: `SARVAM_API_KEY` not yet in `kalo/.env` (`live calls not tested`).

### Test results
- Batch B (`test_engine.py`, `test_review_fixes.py`, `test_sarvam.py`, `test_security.py`): **34 passed, 1 warning in 10.71s**.

### Cuts
- None. Well ahead of 23:15 IST.
