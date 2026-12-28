# Focused audit and KALO branding integration

Based on merged main `ebee375`. All code lives in the `sarvam/` checkout.

## Kept audit fixes

- Confirmed MCP/demo cancellation, serialized completion polling, and atomic self-ratings.
- A 15 MiB request-body cap, bounded fields, database work off the async event loop, shared HTTP client cleanup, and daily log pruning.
- Public HTTPS DNS pinning, bounded downloads, validated redirects, and credential removal on redirects.
- Dictation generation guards, startup identity handling, bounded polling failures, and per-attempt runner recovery markers.
- Explicit fill-gap requirements and selected deadline/risk improvements. Generic token parsing remains low-risk.
- Additional Python/browser regression tests and browser tests in CI.

Main's two-hint policy, unknown-risk approval checks, evidence handling, translation cooldown, multipart document extraction, and exact dependency pins are retained.

## Kept branding changes

- Desktop product name, launch text, permission text, and relevant error messages use KALO.
- Project links replace vendor links. App links default to the local frontend. Desktop updates, kit registries/uploads, and Pro require configuration.
- The docs tool reads bundled project documentation by default and accepts an explicit Markdown docs server.
- Existing executable names, crates, headers, cookies, configuration variables, database fields, storage paths, shipped migrations, and upstream license are preserved.

Bulk capitalization, historical documentation/fixture rewrites, new webhook aliases, packaging changes, and the display-name migration are excluded.

## Validation

The audit code passed 312 Python tests and 14 browser tests. The desktop upgrade helper passed 11 platform-independent tests. The broader pre-trim tree also passed frontend build/type checks and offline Rust tests with five environment-dependent exclusions; those results are not claimed as a full rebuild of this narrowed tree. The final narrowed tree passed 1,031 frontend tests and 14 browser tests. Audit production code is unchanged from the 312-test Python run.

Live teaching, real provider/MCP calls, native microphone behavior, and macOS packaging are not validated by these checks.
