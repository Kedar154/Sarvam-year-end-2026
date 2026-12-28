# Kalo verification and continuation notes

## Basic teaching pipeline implemented

The current service generates task-specific component/decision plans and four-option questions using Sarvam 105B, adapted from the existing Kalo coach. Prism selects the mode and evaluates custom responses against generated rubrics. Wrong answers, uncertainty and clarification keep the decision open; resolved decisions accumulate into the handoff plan. Lead discusses the plan; Partial Assist shows an AI proposal and discusses up to two selected gaps; Direct Helping bypasses learning. Classroom supports custom answers, saved progress, ending learning and editable dictation through the existing Saaras route.

Task contribution summaries are stored per learner/lesson/skill, tagged by mode. Simulated test conversations are excluded. Existing answer-based legacy history is preserved. The basic history does not claim calibrated proficiency or mastery.

Reused the existing 105B endpoint, low-effort coaching pattern and final-content extraction. Reviewed friend fixes at upstream `b358bca` and `fix/audit-bugs` (`3bf936b`); retained equivalent duplicate/stale-answer checks. Five relevant upstream regression tests passed in an isolated checkout. No unrelated audit fixes were merged.

Validation: 92 service tests, 1,030 frontend tests and TypeScript passed. Live acceptance driver: [output/basic-lead-e2e.py](output/basic-lead-e2e.py); results: [output/basic-lead-e2e.json](output/basic-lead-e2e.json). The live test uses generated regression and CSV-import lessons, real Priya/Codex tasks, wrong answers, uncertainty, a Prism-assessed custom answer, repeat submissions and implementation handoff. Generated code was independently checked: three regression tests and four CSV tests passed. See the JSON status for completed live task results.

Scope: generic task-driven generation, exercised on two unrelated task types. This does not establish quality on every possible task. The live journey uses the service API and real agent runtime; native/browser microphone capture was not exercised. Partial Assist was covered by service tests. Existing profiles and saved conversations remain compatible. Changes remain uncommitted.

## Latest continuation: intake fixes

The four intake bugs listed below have now been fixed in the working tree. Negated high-risk mentions no longer override explicit personal/low impact, while independent positive risks remain active. Feature durations no longer match the unrestricted delivery-deadline fallback. New intake values replace collected values when explicitly supplied, with omitted fields preserved. Pending intake consumes only a reply to its current agent-generated Task details card; unrelated operational-card replies pass through unchanged.

Validation: **80 Python service tests passed**, including 24 added regression cases covering parsing, mode selection, correction/restart behavior and operational-card routing. `git diff --check` passed. These are offline service tests using a fake upstream; this continuation did not restart services or repeat the live browser/native journeys. Intake remains heuristic rather than a general natural-language parser.

The full teaching pipeline is still proposed. See [TEACHING_PIPELINE_PLAN.md](TEACHING_PIPELINE_PLAN.md) for the concrete contracts, orchestration, persistence, UI and acceptance plan. All earlier user/Antigravity edits remain in place; changes remain uncommitted.

## Earlier verification

Verified the working tree after the user's Antigravity changes. The final requested UI name is **Kalo**. No intake behavior was changed during this verification pass; the changes made during the pass were branding copy and this report.

## Checks completed

- Python service: **56 tests passed** using `PYTHONPATH=. .venv/bin/pytest -q` in `Sarvam-year-end-2026/sarvam_service`.
- Frontend: **1,029 tests passed** using `npm test` in `loka/frontend` after the final Kalo rename.
- Frontend TypeScript: `npx tsc --noEmit` passed.
- Both repositories: `git diff --check` passed.
- Browser: confirmed Kalo in the loading screen, banner, navigation and connection status. Confirmed the Tasks form has a delivery deadline, Personal project / Production grade selection, and impact selection. Confirmed its task-type dropdown works above the dialog. Closed the form without creating another task.
- Backend reproduction checks used isolated temporary stores and a fake Rust transport. No personal skill evidence was added during this pass.
- Native desktop copy was updated in source, but the macOS desktop application was not built or exercised on this Linux machine.

## Implemented behavior found in the current files

- Settings includes Experience, with existing skills, XP and personal practice/assessment data. Elo was explicitly removed from the requirements. The Loka Pro entry was previously removed from Settings and the command palette.
- Tasks panel creation and recognized task requests in agent chat use the same `intake_request` and `TeachingEngine.decide` evaluation.
- Antigravity removed the manual topic field from the Tasks form. Topic inference currently recognizes linear regression and caching; other tasks generally fall back to `general_engineering`.
- The Tasks form requires a future delivery deadline. Its persistent agent run budget is a separate control.
- Chat asks for missing deadline and impact before deciding a mode. Pending intake survives a service restart through SQLite.
- Teaching and partial-assist task submissions create an unassigned task, send a teaching turn to the selected agent, and return Classroom metadata. The Tasks UI opens that agent, where Classroom opens automatically.
- Teaching question turns have Rust tool/action guards that block implementation. Intake clarification prompts use an existing guarded `clarify_answer` marker.
- Classroom appears in the right panel and has a main-chat `used blackboard` card. It supports follow-up discussion, reopening older conversations and ending learning.
- Classroom release assigns the existing task rather than creating a duplicate, with the discussion decisions attached as a handoff note. Cancellation leaves it unstarted. Retry and restart scenarios are covered by tests.
- Previous live testing verified a Tasks submission opening Classroom, an unassigned task waiting for a question, and cancellation. A separate live scratch test reached release and started its existing task without a duplicate. Its saved report ended while the task was in progress, so it does not prove final implementation completion. That task is no longer returned in the current task list.

## Historical intake bugs (fixed in latest continuation)

1. **Negation is ignored in impact inference.** In `sarvam_service/task_intake.py:95`, high-impact matching happens before low-impact matching. `Build a linear regression baseline. Deadline: 48 hours. Personal project with no production impact.` is interpreted as risk `0.9`, production, and direct helping. It should preserve the explicitly low-impact meaning.
2. **Feature durations can become task deadlines.** In `sarvam_service/task_intake.py:41`, the broad `in/within <duration>` fallback matches implementation requirements. `Build a TTL cache where values expire in 5 minutes. No rush, this is a personal project.` is evaluated with a five-minute deadline and direct helping rather than the stated flexible deadline.
3. **Corrected intake values are ignored.** In `sarvam_service/main.py:629`, previously collected values always win. After `Build a linear regression baseline. Deadline: 48 hours.`, answering `Actually the deadline is 1 hour. Low impact personal project.` still chooses teaching using 48 hours. New explicit corrections must update earlier values.
4. **Operational replies can be intercepted during intake collection.** The `intake_details` branch in `sarvam_service/main.py:614` processes messages with an `answers` field before the normal operational-message bypass. A pending intake followed by an unrelated approval-card answer rewrites that answer into an intake prompt. It should preserve unrelated operational replies, as the teaching-answer branch already attempts to do.

At the earlier verification, these cases were not covered by the existing tests. They now have regression coverage. Temporary original reproduction script: `/tmp/verify_agy_repros.py`.

## Discussed requirements still outstanding

- Teaching is still a fixed design-question / follow-up / release sequence. `teaching_flow.py:35` provides TTL-specific questions and generic questions for everything else. It does not decompose arbitrary tasks into a concept-by-concept learning plan.
- Most questions are not yet MCQs with four options and a fifth custom response. Detailed explanations and option-specific misconception feedback are not represented as structured assessment steps.
- Progression currently depends on whether an answer looks substantive, rather than a persisted mastery or plan-completeness decision. A wrong but sufficiently long answer can advance the flow.
- Lead mode and partial assist currently share the same staged question implementation. The requested distinct partial-assist behavior, with an AI-proposed pipeline and targeted knowledge-gap questions, is not fully implemented.
- Skill history still records answer excerpts and increments familiarity per assessment. The requested skill-ID catalogue, task-based contribution history, lead/partial-assist tags and compaction policy have not been implemented.
- Chat task detection remains heuristic. Routing is shared once a task is recognized, but this is not a guarantee that every possible natural-language task wording is detected.

All code changes remain uncommitted. Preserve the user's Antigravity edits and the existing workspace changes when continuing.
