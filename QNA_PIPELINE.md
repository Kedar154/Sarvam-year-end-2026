# QnA pipeline and UI changes

The repository preserves the standalone Kalo application, including RU's main-branch fixes and BJ's audit fixes, alongside the Classroom integration developed on December 27. These are separate application stacks; fixes in `kalo/` do not automatically change the teaching proxy in `sarvam_service/`.

- `workspace/`: Loka UI, Classroom, Experience, task form, Kalo branding, teaching runtime guards and session fix. Upstream base: godofwar1007/loka at da98a182c2186c2a98689ae76e53937e563e2a2f. Its license is preserved in workspace/LICENSE.
- `sarvam_service/`: Python intake, task-driven QnA plans, Sarvam 105B generation, Prism assessment, existing Saaras transcription and backend task handoff.
- `docs/teaching/`: design and verification notes. Older sections describe historical behavior; the newest section takes precedence.
- `scripts/basic-lead-e2e.py`: live teaching acceptance driver. Uses an authenticated local app session and marked simulated answers that do not add learner contributions. Runtime credentials, transcripts, databases, virtual environments and build caches are excluded.

Lead builds decisions with the learner. Partial Assist presents a proposed plan and asks selected concept questions. Direct helping skips the teaching loop. Questions have four choices plus a custom response, feedback, uncertainty/clarification support and End learning. Completed chat lessons create and assign their implementation task through the backend.

## Local service

Run the Rust API separately on 8082, the Python proxy on 8081 and the frontend on 3000. Existing CLI runner configuration and a local app session are required for execution. Copy sarvam_service/.env.example to sarvam_service/.env and configure the Sarvam key locally. ENABLE_STRUCTURED_LEAD defaults to true.

```sh
cd sarvam_service
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/uvicorn main:app --host 127.0.0.1 --port 8081
```

The frontend in workspace/frontend uses API_URL=http://127.0.0.1:8081. Existing local databases and runtime settings are intentionally not distributed.

## Historical validation before reconciliation

- Python service: 93 tests passed after the chat-to-task handoff fix.
- Frontend: 1,030 tests passed; TypeScript passed before the final backend-only handoff fix.
- Live teaching: regression and CSV-import journeys reached their final plans and task handoffs. The MNIST chat handoff was recovered and assigned to Priya.
- Native microphone capture was not exercised. General task generation was exercised on multiple topics, not validated for every possible task.

The reconciliation preserves the QnA implementation and its history. See [MERGE_RECONCILIATION.md](MERGE_RECONCILIATION.md) for current merge checks. Teaching acceptance testing after the merge is left to the maintainer.
