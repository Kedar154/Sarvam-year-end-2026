# Branch reconciliation

Local integration branch: `merge/reconcile-main-fix-qna`.

## Sources and merge order

| Source | Commit | Preserved work |
| --- | --- | --- |
| RU: `main` | `b358bcadb6aabd3391c9408cd8d368715d6e05ba` | Crash, SSRF, quota, and engine fixes in standalone Kalo |
| BJ: `fix/audit-bugs` | `3bf936b8c9e36efac6732bcfe4f14fd2e08dfca0` | Backend and browser fixes, regression tests, deployment and CI setup |
| `QnA` | `f6db30566ee2bf51902d943de485b007eba7fd3f` | Classroom frontend, Rust workspace, Python teaching proxy, and teaching notes |

Both feature branches descend from RU's main commit. The integration starts there, merges BJ's branch, then merges QnA, using merge commits to retain all three histories. Neither merge required textual conflict resolution.

BJ's changes affect the standalone `kalo/` app; QnA adds `workspace/` and `sarvam_service/` without changing `kalo/`. The combined README retains BJ's screenshots, policy corrections, deployment instructions, and QnA setup links. Follow-up documentation corrects old copy-the-service instructions to match the merged repository layout and distinguishes historical teaching results from current merge checks.

## Validation on the combined tree

- Standalone Kalo: **260 tests passed**, including BJ's audit regressions covering RU's earlier fixes. Ran with Python 3.12 and all dependency versions pinned in `kalo/requirements.txt`. One upstream Starlette/httpx deprecation warning.
- `node --check kalo/web/app.js`: passed with Node 22.24.0.
- `kalo/evals/run.py`: completed; zero unsafe hand-backs, 6/6 risky tasks detected, no false alarms in the fixed 40-task dataset. Core scenarios remain 6/9; the other three request calibration before lead mode. No live Prism calls were made.
- Verified that `kalo/` and the standalone CI workflow match BJ's branch exactly, and that the QnA implementation in `workspace/`, `sarvam_service/` (apart from README corrections), and its acceptance script are preserved.
- Imported QnA files retain existing whitespace issues reported by `git diff --check`; no unrelated source cleanup was included.

Teaching acceptance, teaching unit tests, frontend build/tests, Rust builds/tests, live services, and microphone capture were not run for this reconciliation. The maintainer will test the teaching pipeline. Historical reports under `docs/teaching/` do not establish acceptance of this merged tree.

## Runtime boundaries and publication

The standalone app serves port 8090. Classroom uses the Next.js frontend on 3000, the Python proxy on 8081, and the Rust API on 8082. These stacks have separate configuration, dependencies, and skill stores. Merging their directories does not port Kalo's audit fixes into the teaching proxy or combine their learning policies.

The reconciliation was prepared and committed in the isolated `merge-reconcile/` worktree. Existing dirty checkouts were left intact. After reviewing the local merge, the maintainer requested publication to remote `main`. Publication uses a normal fast-forward push; the source feature branches are unchanged.
