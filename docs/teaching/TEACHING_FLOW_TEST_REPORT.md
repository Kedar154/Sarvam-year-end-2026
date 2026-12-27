# Teaching flow verification

Verified December 27, 2026 against the running local application, Priya's existing main session, the Sarvam decision service, the Rust API, PostgreSQL and the Codex runner using GPT-5.6 Luna.

The complete teaching-to-code flow passed 13 live checks. The original task requested a Python TTL cache, tests and a 48-hour deadline. It contained no request to teach, ask questions or pause for design decisions.

## Changes

- Python stores a teaching conversation per authenticated user and agent in `sarvam_service/data/teaching_flows.sqlite3`. The file is private and ignored by Git. Stages survive service restarts.
- Teaching Mode starts with a design question. The proxy checks that the agent actually posted a question before accepting an answer, then requests feedback and a follow-up. Implementation is released after the follow-up answer.
- Short answers, clarification questions and explicit uncertainty keep the stage open and request a concrete example plus a simpler question. These are not scored as demonstrated understanding.
- During question turns, the Loka MCP dispatcher rejects write tools, including task creation, start and delegation. The coordinator also blocks start actions and automatic assignment starts. Ask actions become ordinary waiting replies, avoiding the normal pre-work clarification machinery.
- Operational permission answers, commands, side threads and decision corrections retain their existing routes. Explicit skip and cancel commands remain available.
- A relative deadline such as `Deadline: 30 minutes from now` now reaches the deadline policy without requiring a custom header.
- Skill evidence uses the signed-in account rather than the shared `default_dev` profile. Marked automated test conversations do not score simulated answers.
- Codex warm-session replacement now waits for the previous process to shut down before resuming the same thread.

## Live test

Driver: [output/teaching-flow-e2e.py](output/teaching-flow-e2e.py).

Transcript and checks: [output/teaching-flow-e2e.json](output/teaching-flow-e2e.json).

1. A normal TTL-cache task selected Teaching Mode.
2. Priya asked how to store a cached value and determine expiration.
3. No task appeared during an eight-second wait before answering.
4. An uncertainty answer kept the first stage open.
5. Priya explained TTL with clock times 10, 15 and 16, then asked a simpler question.
6. No task appeared after that uncertainty answer.
7. A substantive design answer advanced to feedback and a follow-up.
8. Priya corrected the deliberately incorrect claim that wall-clock adjustments would not affect expiration, recommended a monotonic clock, and asked about tests without sleeping.
9. No task appeared during another eight-second wait for the follow-up answer.
10. A fake-clock test strategy released implementation.
11. Priya gave feedback before announcing the coding task.
12. The coding task completed successfully.
13. The skill profile before and after the automated answers was identical.

The first automated attempt exposed a Codex active-writer conflict during warm-session replacement. After fixing shutdown ordering, the test resumed the same saved conversation and completed. Priya's history was preserved. Later warm-session replacement completed successfully as the task result returned to her main session.

Quest: `0d2836bb-823e-4afe-9489-8175c5f8e604`, **Build E2E Python TTL cache**, status `done`.

Generated files are under `loka/target/local-dev/runner/workspaces/tasks/0d2836bb-823e-4afe-9489-8175c5f8e604/scratch/ttl_cache/`. Independently ran `python3 -B -m unittest -v test_cache`: **5 passed**, covering expiration, overwriting, deletion, independent lifetimes and the exact expiry boundary. No Git initialization, commit or push was requested.

## Automated validation

- Python service: **30 passed**. Covers staged conversation, restarts, failed delivery, unauthorized users, separate learners, duplicate answers, uncertainty, clarification questions, teaching cards, urgent deadlines, operational answers, explicit skip, and exclusion of simulated test answers from skill scoring.
- Rust teaching-stage test: **1 passed**.
- Loka house-rule checks: **12 passed**.
- Both Rust runtime binaries built successfully. Git whitespace checks passed.

## Limits

This verifies the text conversation and scratch coding flow. It does not establish teaching quality across every topic, microphone input or every CLI backend. Priya still generates explanations and assesses misconceptions; the code enforces stage transitions and prevents implementation during question turns. Teaching Mode uses two design stages, with additional scaffolding turns for uncertainty. Urgent/direct mode remains nonblocking, and Partial Assist retains its existing behavior. The full Rust workspace test suite was not run.
