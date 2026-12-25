# Kalo

A skill layer on top of [Loka](https://github.com/Warlord-K/loka) that decides how much of each coding task you should do yourself, so AI saves you time without making you forget your skills.

Built for the Sarvam Year-End Hackathon 2026 (Resolution 04: Learn a New Skill).

## Credits and licence

Kalo builds on top of **Loka** (`https://github.com/Warlord-K/loka`), which is licensed under **AGPL-3.0**. The repository keeps Loka's `LICENSE` intact.

- **What existed (Loka):** the persistent coding agent workspace, Rust API (`api/`), runner (`agent/`), shared SQL store (`shared/`), desktop app (`desktop/`), migrations (`migrations/`), and Next.js frontend (`frontend/`).
- **What we are building this week (Kalo):** the `kalo/` skill layer (deterministic rules engine, skill confidence ledger, Sarvam API wrappers, FastAPI server, web UI, eval harness, and Loka MCP integration) plus minimal optional dictation rewrite wiring in `frontend/` later in the build.

## Current status (Phase 1)

Implemented and tested in this directory:

- `config.py`: env loading from `kalo/.env` and request timeouts (`KALO_PUBLIC=1` forces demo runner).
- `engine/skills.py`: skill score, familiarity, and confidence calculation (pure functions, no AI calls).
- `engine/rules.py`: deterministic mode selector returning `direct`, `assist`, `lead`, `ask_skill`, or `ask_level` (pure functions, no AI calls).
- `sarvam/client.py`: shared async `httpx` client with `api-subscription-key` auth, single retry on timeout/429/5xx, secret redaction, and usage hook.
- `sarvam/prism.py`: Sarvam Prism Decisions API wrapper (`/v2/systemone`) for 17-skill tagging, harm risk flagging, probability-weighted answer scoring, and 4-part design completeness checks, with fail-soft parsing.
- `tests/test_engine.py` and `tests/test_prism.py`: unit and mock-transport tests.

Not yet built or run:

- Store, risk detector, task flow state machine, HTTP API, web UI, `LokaRunner`, `DemoRunner`, Saaras/Bulbul/Document AI wrappers, and eval harness (Phases 2 to 8).
- Live Sarvam Prism check: **not run yet** (requires `SARVAM_API_KEY` in `kalo/.env`).

## Setup and tests

From `kalo/`:

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
```

To run one live Prism check after adding your key to `kalo/.env` (copy from `kalo/.env.example`):

```powershell
.\.venv\Scripts\python -m sarvam.prism "Add a cache in front of the product list endpoint"
```

Never commit `kalo/.env` or `kalo/*.db`. Both are listed in the repository `.gitignore`.
