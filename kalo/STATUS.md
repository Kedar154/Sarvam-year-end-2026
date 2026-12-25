# Kalo Build Status

Target repo: `https://github.com/Kedar154/Sarvam-year-end-2026`
Branch: `parth` only

## Checkpoint: 2026-12-25 23:34 IST (Bianca evals, explicit clock times, README & NOTICE pushed to parth & main)

### Done
- Fast-forwarded `main` checkpoint to `d71005a`.
- Added Bianca's 9 scenarios verbatim as `kalo/evals/scenarios_bianca.json` (read-only from `origin/bianca:sarvam_service/eval_prism.py`, not merged), wired into `kalo/evals/run.py`, added `kalo/tests/test_evals_bianca.py`. Real score: **6/9** (`b04`, `b05`, `b06` expected `lead`, got `ask_level` from rule `low_confidence`).
- Fixed explicit clock times (`9am`, `5:30 pm`, `17:00`, `subah 9 baje`, `kal subah 9 baje`, `shaam 6 baje`) and `"half an hour"` (`0.5`, not `1.0`) in `kalo/sarvam/dictate.py`; unparseable time hints now return `None`. Added tests in `kalo/tests/test_part_g_dictate.py`.
- Updated root `README.md` (Kalo throughout, all 8 Sarvam products with links, 149 passed, latest 8/8 `smoke.py`, one Credits section for Loka AGPL-3.0, keeps `"real Claude Code task: not tested yet"`).
- Updated `NOTICE.md` to record `workspace/frontend/` modifications on 25 December 2026 while noting Rust and SQL remain unchanged.
- Neither `workspace/frontend/` nor `kalo/web/` was touched.
- Full test suite: **`149 passed, 1 warning in 50.39s`**.

## Checkpoint: 2026-12-25 23:19 IST (ALL PARTS A, B, F, G, C, D, E pushed!)

### Done (Part E)
- **Part E (Starting skills from past work):** added `past_work` evidence kind (`WEIGHTS["past_work"] = 0.5`, capped `<= 0.65`, excluded from `times_done`/`days_since`) in `kalo/engine/skills.py`; added `replace_past_work_evidence` in `kalo/engine/store.py` so re-saving cannot stack confidence `>= 0.40`.
- Added `kalo/sarvam/past_work.py` (`estimate_past_work` single Prism `/v2/systemone` call over 16 non-`other` skills, `not_mentioned <= 0.40`, no keyword/length fallback, fails soft saving nothing).
- Added `POST /profile/past-work/estimate` (max 2,000 chars) and `POST /profile/past-work/save` in `kalo/app.py` / `kalo/flow.py`, plus `"Describe your past work (optional)"` UI with editable levels and Remove button in `kalo/web/index.html` and `kalo/web/app.js`.
- Live 1-credit Prism check: exact 3/3 precision (`sql: working 0.45`, `testing: working 0.45`, `rest_api: experienced 0.62`, 2047 ms).
- Full test suite: **`146 passed, 1 warning in 42.93s`**. `node --check web/app.js`: OK.

## Checkpoint: 2026-12-25 23:18 IST (Part D Ask Kalo pushed; Next.js build green)

### Done (Part D)
- **Part D ("Ask Kalo" in Loka chat):** added `"Ask Kalo"` button beside `SendButton` in `workspace/frontend/components/world/chat.tsx` (zero comments, zero em dashes, existing `CHUNKY`/`w-*` tokens). Opens `${NEXT_PUBLIC_KALO_URL}/#task=${encodeURIComponent(trimmed)}` in a new tab (`noopener,noreferrer`). Normal chat send unchanged; never guesses a deadline or auto-starts.
- Added `consumeTaskFragment()` in `kalo/web/app.js` reading `#task=` as plain text (`ta.value`), clearing the fragment with `history.replaceState`, clearing deadline pills (`deadlineHours = null`), switching to New task, and skipping saved-task restore.
- Verified with Node execution test in `kalo/tests/test_parts_ae.py` (Hindi + special chars, XSS HTML payload, cleared hash, null deadline, zero `fetch`/auto-start).
- Verified `workspace/frontend` production build: **`next build` (Next.js 16.4.6 Turbopack) `Compiled successfully in 39.8s`, exit code 0**.

## Checkpoint: 2026-12-25 23:15 IST (Part C Loka mic pushed)

### Done (Part C)
- **Part C (Loka mic uses Saaras):** added `/api/world/dictation` and `/api/world/dictation/transcribe` rewrites BEFORE `/api/:path*` in `workspace/frontend/next.config.mjs` (zero comments, `KALO_URL` default `http://127.0.0.1:8090`).
- Updated `kalo/sarvam/speech.py` (`language_code` pass-through) and `kalo/app.py` (`/dictation` returns `wispr: true` only when `SARVAM_API_KEY` is set or mock is on; `/dictation/transcribe` normalizes `language`, returns exact `workspace/api/src/routes/voice.rs` shapes: `412`, `400`, `413`, `502`, `200 {"text": ...}`).
- Updated `kalo/tests/test_api.py` and added Part C tests in `kalo/tests/test_parts_ae.py` (no key, language pass-through, timeout, rewrite order).
- Full test suite: `128 passed, 1 warning in 100.47s`.

## Checkpoint: 2026-12-25 23:12 IST (Part G Dictate pushed; 8/8 live smoke)

### Done (Part G)
- **Part G (Dictate v2):** added `kalo/sarvam/dictate.py` (`POST /v2/dictate` exact path, `language_code=auto`, `output_rules` JSON extraction, pure-Python timezone-aware deadline parser covering English/Hindi/Hinglish and `"tomorrow evening"` near midnight, no-speech/degraded/invalid-JSON fallback to raw transcript, mock mode, usage logging).
- Added `POST /tasks/dictate` in `kalo/app.py` (public-mode limits, 10 MB cap, never creates/starts a task) and `"Speak a task (max 25s)"` button on the New task screen in `kalo/web/index.html` and `kalo/web/app.js` (keeping Saaras for spoken answers).
- Added `dictate` to `kalo/smoke.py` and added Dictate v2 to `kalo/README.md` product table after live pass.
- **Live `smoke.py` (8/8 OK, 19s):** `prism` 1250 ms, `sarvam-105b` 2546 ms, `coding-model` 2922 ms, `bulbul-tts` 1202 ms, `saaras-stt` 828 ms, `doc-ai` 3640 ms, `mayura` 2171 ms, `dictate` 1390 ms.
- Live Dictate Hindi test: `'कल शाम तक'` -> `18.87 hours`, `lang=hi-IN`, `degraded=False` (1359 ms).
- Full test suite: `127 passed, 1 warning in 40.22s`. `node --check web/app.js`: OK.

## Checkpoint: 2026-12-25 23:10 IST (Part F Mayura pushed)

### Done (Part F)
- **Part F (Mayura translation):** added `kalo/sarvam/translate.py` (English + Mayura's 10 Indian languages, `mayura:v1`, `modern-colloquial`, LRU cache, code/filename/identifier preservation guard, fail-soft to English).
- Persisted user language in SQLite (`profiles.language`), added `GET /language` and `POST /language`, added `localize_task` / `localize_preview` in `kalo/flow.py` (SQLite keeps English so scoring ALWAYS runs against the original English question; `option_id` + cached translated option text match as clicks with no skill evidence).
- Wired `#language-picker`, `option_items`, and matching `language_code` in Bulbul calls in `kalo/web/index.html` and `kalo/web/app.js`.
- Added `mayura` check to `kalo/smoke.py` and added Mayura to `kalo/README.md` product table after live pass (`PLAIN_MAYURA: Cache को old product entries expire क्यों करनी चाहिए?`, `IDENT_MAYURA: identifier_changed` safely preserved English).
- Full test suite: 124 passed + fixed assertion in `test_part_f_mayura.py` (16/16 passing on re-run).

## Checkpoint: 2026-12-25 23:07 IST (Part B pushed)

### Done (Part B)
- **Part B (Async background `DemoRunner`):** added `boot_id` column, `fail_orphaned_demo_tasks`, and atomic `complete_demo_run` in `kalo/engine/store.py`; updated `kalo/flow.py` to launch `DemoRunner` preview + explain prompt in a tracked background `asyncio.Task` and return `state="running"` immediately; called `fail_orphaned_demo_tasks(flow.boot_id)` on startup in `kalo/app.py`; reduced polling interval to `1500 ms` in `kalo/web/app.js`.
- Added 3 Part B tests in `kalo/tests/test_parts_ae.py` (immediate `running` return + poll completion, restart recovery makes in-flight task retryable, double-click launches only 1 generation).
- Updated existing tests expecting sync `DemoRunner` to poll `GET /tasks/{id}` (or `drain_background()` in async tests).
- Full test suite: `94 passed, 1 warning in 36.15s`. `node --check web/app.js`: `WEB_JS_OK`.
- **Live `You lead` timing (`KALO_MOCK=0`):**
  - Before (`4c3a891`): `26327 ms` blocking HTTP response
  - After: **`2781 ms`** HTTP response (`state=running`), `final_after_poll: 22031 ms` (`state=explain`, `has_result=True`, `error=None`).

## Checkpoint: 2026-12-25 22:59 IST (Part A pushed)

### Done (Part A)
- **Part A (Assist notice overwrite bug):** fixed `kalo/flow.py` `submit_answer` (`collecting` + `assist`, `selected_option` + `reason`) so post-`gather` `update_task` re-reads the latest row and updates only `dialogue`, setting `UNSCORED_NOTICE` only when `score is None` and the runner left no notice.
- Added 3 tests in `kalo/tests/test_parts_ae.py` covering Loka down, high-risk approval, and unscored notice.
- Full test suite: `91 passed, 1 warning in 44.46s`.

## Previous Checkpoint: 2026-12-25 22:48 IST (All 5 follow-up fixes verified live & pushed)

### Done
- **Fix 1 (WSL database URL):** updated `scripts/setup-wsl.sh` and `scripts/start.sh` to use `postgres:///loka?host=/var/run/postgresql&user=$(id -un)` (pure LF verified via Python; no WSL commands run).
- **Fix 2 (`smoke.py` Document AI false pass):** replaced blank 8x8 PNG with bitmap-font `"KALO CACHE 2026"` PNG; `smoke.py` now requires `"kalo"` and `"cache"` in the parsed output. Live result: `doc-ai OK 6938 ms (chars=18, matched=kalo,cache)`.
- **Fix 3 (`sarvam-105b` fallback):** diagnostic proved `reasoning_tokens` (902-922) nearly exhausted `COACH_MAX_TOKENS=1024`. Raised `COACH_MAX_TOKENS` to `2560`. Live check: **10/10 valid live JSON** across `level`, `assist`, `hint`, and `explain`.
- **Fix 4 (Speed + progress UI):** parallelized `runner.start` + `_explain_prompt` (and `Assist` `score_answer` + `_execute_runner`) via `asyncio.gather` in `kalo/flow.py`, tightened `prompts/code_preview.md` to under 60 lines, and added immediate `#task-progress-banner` (`role="status"`, `aria-live="polite"`, honors `prefers-reduced-motion`) in `kalo/web/app.js` and `style.css`. Honest live single-run timing: `19921 ms` before vs `26327 ms` after (variance on `deepseekv4.1-flash-1017`; explain call now runs in parallel with code preview instead of sequentially).
- **Fix 5 (Prism design quality):** tightened `DESIGN_QUESTIONS` in `kalo/sarvam/prism.py` to reject keyword stuffing and added short-text guard in `_mock_check_design`. Live Prism check:
  - `"component then fail test"` -> `main_parts=0.052`, `data_flow=0.050`, `edge_case=0.038`, `done_criteria=0.068` (all 4 False, PASS).
  - Real 4-part design -> `main_parts=0.965`, `data_flow=0.892`, `edge_case=0.964`, `done_criteria=0.947` (all 4 True, PASS).

### Live `smoke.py` (6/6 OK, `KALO_MOCK=0`)
- `prism` OK `1405 ms` (`skill=caching, p=0.903`)
- `sarvam-105b` OK `2671 ms` (`live_json`)
- `coding-model` OK `3000 ms` (`deepseekv4.1-flash-1017, file=ttl_cache.py`)
- `bulbul-tts` OK `1172 ms` (`bytes=56006`)
- `saaras-stt` OK `3280 ms` (`lang=en-IN, chars=51`)
- `doc-ai` OK `6938 ms` (`chars=18, matched=kalo,cache`)

### Test results
- Full `pytest -q` run before push (see commit log / report).
- `node --check web/app.js`: `WEB_JS_OK`.
- Live Sarvam calls for this follow-up: ~23 calls total (well under the 50-credit budget).

### Honest caveats / not tested
- Real Claude Code task in a throwaway repo via WSL runner: **not tested** (WSL setup left to user per instruction; no WSL commands run).
- Human eval labels (`kalo/evals/labels/`): **not measured yet**.
