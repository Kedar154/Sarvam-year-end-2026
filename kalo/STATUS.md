# Kalo Build Status

Target repo: `https://github.com/Kedar154/Sarvam-year-end-2026`
Branch: `parth` only

## Checkpoint: 2026-12-25 22:04 IST (4 contract fixes merged & verified)

### Done
- Phase 1 scaffold, engine, Prism wrapper, AGPL-3.0 `LICENSE`, `KALO_MASTER_HANDOFF.md`, and frozen `kalo/CONTRACT.md` pushed to `parth`.
- Full integrated build from Agents A (Backend), B (Sarvam), C (Web UI), and D (Quality/Eval/README) pushed to `parth` (`73ea323`).
- Applied all 4 coordinator contract fixes:
  1. **Answer leak fixed:** stripped `prompt.expected_key_point` from every API response in `flow.format_task` while keeping it server-side for Prism scoring; updated `CONTRACT.md`; added response-wide assertions in `tests/test_api.py`.
  2. **Whole-word matching fixed:** updated `concurren` to `\bconcurren(?:t|cy)\b` in `sarvam/prism.py`, confirmed `product` does not match `prod` in `engine/risk.py`, updated `CONTRACT.md`, added tests for `pricing`, `latest`, `platform`, and the main cache/product demo task (`caching`, LOW risk).
  3. **False `practise` reason fixed:** when `score < 40` (and not rusty), `format_reason` now returns `"{skill_label} is new to you, but you only have {time}. You make the key decision and I'll do the rest."`; kept rusty and `score >= 40` reasons intact; added unit test in `tests/test_flow.py`.
  4. **Demo API test added:** `tests/test_api.py` tests `beginner` profile + `"Add a cache to the product list endpoint"` through the HTTP API: `1h -> direct`, `24h -> assist` (exact new reason), `144h -> lead` (plus live `preview`).

### In progress
- Browser QA subagent running end-to-end checks and capturing screenshots of all 4 screens on `http://127.0.0.1:8090` (`KALO_MOCK=1`). Will restart mock server daemon after it completes if needed to verify updated reason text live.

### Blocked
- None. Live Sarvam smoke check pending check of `kalo/.env` after browser QA completes.

### Test results
- `kalo/.venv/Scripts/python.exe -m pytest -q`: **62 passed, 1 warning (Starlette httpx deprecation) in 32.63s**.
- `kalo/.venv/Scripts/python.exe evals/run.py`: **40 tasks, 16 skills, 14 Hindi/Hinglish, `unsafe_handbacks`: `engine.rules.decide = 0`, `always_assist = 11`**. Human labels: `not measured yet (no label files found in evals/labels/)`.
- `node --check web/app.js`: `WEB_JS_OK`.
- Browser checks: in progress.
- Live Sarvam API calls: not tested yet.

### Cuts
- None needed (well ahead of the 23:15 IST deadline). Optional voice and photo upload are implemented with fail-soft fallbacks and mocked tests.
- Skipped per override: Phase 3 (`LokaRunner` stubbed as not connected), Loka frontend edits, Voice Agents, Mayura, Dictate, Cowork, deployment, human eval.
