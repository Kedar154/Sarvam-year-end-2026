# Local workspace

This folder contains the Rust workspace, browser frontend, desktop source, database migrations, and Python teaching service used by the local Kalo app.

Start the app from this directory:

```sh
python3 scripts/run-local.py
```

From the parent SARVAM directory, `./run-workspace.sh` runs the same launcher. Stop the foreground launcher with Ctrl+C to stop its three services.

| Service | Source | Address |
| --- | --- | --- |
| Browser frontend | `frontend/` | `http://127.0.0.1:3000` |
| Teaching service | `sarvam_service/` | `http://127.0.0.1:8081` |
| Rust API | `api/`, `agent/`, `shared/` | `http://127.0.0.1:8082` |

The existing PostgreSQL container and database are retained. Local settings, the app session key, teaching history, installed frontend dependencies, Python environment, and Rust executables were carried over. The standalone `../kalo/` app remains separate.

Runtime files and logs live under `target/local-dev/`; service logs and process IDs are under `target/local-dev/app/`. The launcher uses the existing compiled Rust executable. Rebuild after editing Rust source. The preserved font cache under `target/local-dev/fonts/` serves the original font files during local frontend compilation without Google Fonts downloads.

The source was copied from `archive/pre-consolidation-2026-12-28/loka/`, with its existing working-tree changes. The frontend was verified against `.kalo-world-runtime/frontend/`, and the teaching service came from `archive/pre-consolidation-2026-12-28/Sarvam-year-end-2026/sarvam_service/`. Original folders were retained. A file hash manifest is saved in `target/local-dev/consolidation-manifest.json`.

Local credentials, runtime state, dependency directories, and build output are ignored by Git.
