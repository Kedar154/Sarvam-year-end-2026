# Kalo

A workspace skill layer on top of [Loka](https://github.com/Warlord-K/loka) that decides how much of each coding task you should do yourself, so AI saves you time without making you forget your skills.

Built for the Sarvam Year-End Hackathon 2026 (Resolution 04: Learn a New Skill).

## Credits and licence

Kalo builds on top of **Loka** (`https://github.com/Warlord-K/loka`), which is licensed under **AGPL-3.0**. This repository keeps Loka's `LICENSE` (AGPL-3.0) intact.

- **What existed (Loka):** the persistent coding agent workspace, Rust API, runner, shared SQL store, desktop app, migrations, and Next.js frontend in `https://github.com/Warlord-K/loka`.
- **What we are building this week (Kalo):** the `kalo/` skill layer (deterministic rules engine, skill confidence ledger, Sarvam API wrappers, FastAPI server, web UI, failure/security tests, and eval harness).

## Current status

- Phase 1 (committed): `kalo/` scaffold, pure skill confidence and rules engine (`engine/skills.py`, `engine/rules.py`), Sarvam Prism wrapper (`sarvam/prism.py`), unit and mock-transport tests.
- In progress: FastAPI backend, SQLite ledger, Sarvam chat/speech/docs wrappers, web UI, failure/security tests, and eval harness.
- Live Sarvam API calls: not tested yet.

## Quick start (Phase 1 tests)

```powershell
cd kalo
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python -m pytest -q
```

Copy `kalo/.env.example` to `kalo/.env` before running any live Sarvam call. Never commit `kalo/.env` or `kalo/*.db`.
