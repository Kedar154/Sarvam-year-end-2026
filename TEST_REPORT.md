# Local test results for bianca

Source: `Kedar154/Sarvam-year-end-2026`, branch `bianca`, commit
`a5eaf016ab366388ca707134513a7bc772e4a3f0`.

The branch contains the Python service and a root README. It does not contain
Loka's Rust workspace, frontend, or database setup. The screenshot's
`cargo run -p loka-api` instruction requires a separate Loka checkout.

## Results

- Original offline suite: **6 passed**.
- Suite after local fixes and regression coverage: **19 passed**.
- Demo tested in a browser: relaxed deadline selects `teaching_mode`, urgent
  production selects `direct_helping`, moderate skill selects `partial_assist`.
- Browser context saving and explanation reassessment respond successfully.
- Live local HTTP checker runs successfully with the supplied Sarvam key,
  including real Prism decision/reassessment and Saaras requests. Loka's backend
  is now also running and independently verified through its readiness endpoint.
  A real frontend-to-Codex coding quest also passed; see
  `../END_TO_END_TEST_REPORT.md` for the complete flow results.
- Python compilation, shell syntax, JavaScript syntax, and Git whitespace checks pass.
- Missing-backend requests return 502; empty uploads return 400; Loka dictation
  without a key returns 412.

The initial browser tests used `deterministic_fallback` or `hard_guardrail`,
and heuristic reassessment. After configuring the supplied key, live tests
verified:

- Direct Prism decision: `teaching_mode`, selected probability approximately
  0.9794, latency 162.6 ms.
- Direct Prism skill reassessment: returned 67.2 for the smoke-test fixture,
  latency 105.4 ms. This is model output, not validated skill measurement.
- Direct Saaras call: accepted the synthetic tone and returned an empty
  transcript, latency 169.0 ms. This verifies auth/connectivity, not speech quality.
- Through the running FastAPI service: relaxed task selected `teaching_mode`
  with source `sarvam_prism`; urgent production task selected `direct_helping`
  with source `hard_guardrail`. Skill reassessment also used `sarvam_prism`.
- The Loka dictation adapter successfully sent a live Saaras request and returned
  an empty transcript for its generated tone.

The README's historical nine-scenario evaluation was not rerun.

## Local fixes

1. **All demo buttons failed:** Python interpreted a JavaScript `\n` inside the
   embedded HTML as a literal newline in a quoted string. Made the HTML a raw
   string and added a syntax check against the served script.
2. **Invalid teaching metadata blocked messages:** nonnumeric or out-of-range
   skill headers produced 500 responses. Invalid optional teaching metadata now
   forwards the original message to the backend unchanged.
3. **Compressed proxy responses broke clients:** HTTPX decompressed the body,
   while the proxy retained `Content-Encoding: gzip`. Removed that header for
   buffered responses so clients do not attempt to decompress the body twice.
4. **Sarvam transport failures produced 500 responses:** timeouts and connection
   errors were not converted into the application's error type. They now use
   the existing reassessment fallback or return a controlled 502 for speech.

Changes are local and uncommitted. Nothing was pushed to GitHub.

## Run locally

The service has a local virtual environment and a gitignored `.env` containing
the supplied key, with file permissions 0600. The demo is running at
<http://127.0.0.1:8081/demo> with reload enabled.

To restart from the repository root after stopping the existing server:

```bash
bash sarvam_service/run.sh
```

To rerun the checks:

```bash
cd sarvam_service
.venv/bin/python -m pytest -q
.venv/bin/python verify_integration.py
```

Node.js is needed for the JavaScript regression test; it is skipped if Node is
unavailable. This environment has Node 22 and Python 3.12. The dependency ranges
are unpinned; the passing run reports one FastAPI/Starlette warning about the
HTTPX test-client integration being deprecated.

## Remaining live validation

The supplied key is configured and the server has been restarted. Upload a short
spoken audio clip in the demo to test transcription quality; generated tones do
not verify it. Keep `.env` out of commits.

The Loka backend now runs on port 8082 with PostgreSQL 17 on localhost port
15432. All 197 migrations applied. Authenticated profile/agent reads, readiness,
and the event-stream handshake pass through the Python proxy; unauthenticated
protected reads correctly return 401. See `../BACKEND_SETUP.md` for source
version, restart commands, and credential locations.

The frontend and runner are now running. A browser-submitted task received the
teaching wrapper, ran as a real Codex quest, produced two Python files, passed
eight tests, and returned a completion report to the UI. Operational approval
cycles and frontend microphone dictation remain unverified. Host Rust/Cargo
were not installed; the API and runner were built using the official Rust
Docker image.
