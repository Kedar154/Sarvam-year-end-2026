# Kalo Build Status

Target repo: `https://github.com/Kedar154/Sarvam-year-end-2026`
Branch: `parth` only

## Checkpoint: 2026-12-25 21:59 IST (ahead of 10:25 / 10:40 slots)

### Done
- Phase 1 scaffold, engine, Prism wrapper, AGPL-3.0 `LICENSE`, `KALO_MASTER_HANDOFF.md`, and frozen `kalo/CONTRACT.md` pushed to `parth`.
- Agent A (Backend): `config.py`, `engine/store.py`, `engine/risk.py`, `flow.py`, `runners/{base,demo,loka}.py`, `app.py`, `tests/test_flow.py`, `tests/test_api.py`.
- Agent B (Sarvam): `sarvam/{client,prism,chat,speech,docs}.py`, `prompts/*.md`, `smoke.py`, `tests/test_sarvam.py`.
- Agent C (Web UI): `web/{index.html,style.css,app.js}` with Loka warm paper/ink palette, responsive 380px layout, strict XSS-safe DOM rendering, mock mode banner, sample profile switcher, live deadline slider, mic/photo upload, and all 4 screens.
- Agent D (Quality/Eval/README): `tests/{test_failures,test_security}.py`, `evals/{tasks.json,run.py}` (40 tasks, 14 Hindi/Hinglish), updated root and `kalo/` READMEs, and cross-review.
- Integration fixes:
  - `kalo/flow.py`: keep task in `ready` when `LokaRunner` returns `not_connected` (instead of `failed`).
  - `kalo/sarvam/chat.py`: retry `generate_code_preview` once when `coding_model` is already the default DeepSeek model.
  - `kalo/tests/{test_failures,test_security}.py`: avoid `importlib.reload(flow)` colliding with `FlowError` identity across tests.

### In progress
- Starting real browser verification on `http://127.0.0.1:8090` with `KALO_MOCK=1` and capturing screenshots of all 4 screens.

### Blocked
- None. `SARVAM_API_KEY` not yet checked/present in `kalo/.env` for live smoke test (will check right after browser verification).

### Test results
- `kalo/.venv/Scripts/python.exe -m pytest -q`: **59 passed, 1 warning (Starlette httpx deprecation) in 28.13s**.
- `kalo/.venv/Scripts/python.exe evals/run.py`: **40 tasks, 16 skills, 14 Hindi/Hinglish, `unsafe_handbacks`: `engine.rules.decide = 0`, `always_assist = 11`**. Human labels: `not measured yet (no label files found in evals/labels/)`.
- `node --check web/app.js`: `WEB_JS_OK`.
- Browser checks: in progress next.
- Live Sarvam API calls: not tested yet.

### Cuts
- None needed so far (ahead of schedule). Optional voice and photo upload are implemented with fail-soft fallbacks and mocked tests.
- Skipped per override: Phase 3 (`LokaRunner` stubbed as not connected), Loka frontend edits, Voice Agents, Mayura, Dictate, Cowork, deployment, human eval.
