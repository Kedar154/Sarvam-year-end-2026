# Kalo teaching pipeline implementation plan

This is the proposed implementation of the agreed Lead, Partial Assist and direct-helping behavior. Only the intake fixes described in the verification report have been implemented in this continuation.

## 1. Keep intake shared and make its result explicit

Keep Tasks and recognized chat requests on `task_intake.py` and `TeachingEngine.decide`. Preserve deadline/risk guardrails. Collect missing details before teaching. Distinguish delivery deadline from agent run budget and feature durations. Accept corrections during collection; operational replies stay on their existing route.

Next extend intake with field provenance and a normalized absolute deadline so remaining time can be recalculated after restart. Scope state to authenticated user, task and Classroom rather than relying on one current lesson per agent. Allow users to inspect and correct inferred concepts and assumptions. Unknown concepts remain unknown rather than receiving invented proficiency.

## 2. Introduce structured plans and contracts

Add versioned Pydantic contracts in a dedicated teaching schema module:

| Object | Core fields |
| --- | --- |
| TaskPlan | task ID, revision, constraints, components, decision dependencies, mode, assumptions |
| Component | component ID, objective, skill IDs, required decisions, dependencies |
| Decision | ID, component ID, context, constraints, alternatives, resolution, rationale, status |
| Question | ID, plan revision, decision ID, skill ID, context, one question, four option IDs/texts, custom-answer support, rubric version |
| Assessment | response kind, criterion results, misconception codes, assistance received, outcome, evaluator version, verification status |
| Contribution | user/task/skill IDs, Lead or Partial Assist tag, components discussed, outcome summary, support level, timestamp, source/version |

Keep answer keys, rubrics and option-specific feedback server-side until feedback is due. A decision being resolved is distinct from a learner demonstrating understanding. A valid design alternative can resolve a decision even if it differs from the proposed plan.

## 3. Build task decomposition before question generation

Add a planner that produces bounded components and decisions from the actual task. Map to a small extensible skill catalogue with stable IDs and aliases. Resolve prerequisites and use per-skill history to choose depth; one strong skill must not hide another weak skill. Set a discussion budget and expose the remaining decisions so the lesson has a clear stopping point.

For a regression task, components might include data preparation, training, baseline and evaluation; decisions could cover split-before-preprocessing, training-only imputation, baseline construction and suitable error metrics. The planner must tie each decision to a requirement or explicit assumption in this task.

Use a generation-capable provider interface for structured planning, questions and explanations. The existing Sarvam client exposes Prism classification/scoring and transcription; it does not yet provide a general plan generator. Verify the supported generation interface before choosing its implementation. Retain Prism for bounded decisions where appropriate. In offline tests, inject structured fixtures.

## 4. Generate and validate one focused question at a time

Add a question builder using the current decision, task constraints, prerequisites and learner history. Require four distinct plausible options plus custom input, a predeclared rubric, and explanations for the alternatives. Use deterministic schema/reference checks plus a separate relevance/ambiguity review. Schema validity alone cannot establish teaching quality.

Reject generic questions, missing context, unrelated skills and ambiguous choices. Allow bounded regeneration; if it still fails, show that teaching is unavailable and offer retry or continue with AI. Do not silently substitute the current generic two-question fallback.

## 5. Replace answer-count progression with persisted decision states

Refactor `teaching_flow.py` into an orchestrator:

`intake -> planning -> explaining/awaiting_response -> assessing -> feedback -> next_decision -> ready -> released`

Also support paused/error/cancelled states. Classify responses before assessment: option/custom answer, uncertainty, clarification, question-quality feedback, skip and cancel. Explicit UI actions handle the common cases; classify free text with an uncertain result that cannot advance or award credit.

Persist question ID, plan revision and event ID. Reject stale responses, deduplicate retries and commit state only after successful operations. Use transaction/revision checks for concurrent replies. Delivery and task release need recoverable records so a crash does not duplicate dispatch or learning credit. An assessment outage leaves evidence pending/unverified.

Lead builds the plan with the learner. Known concepts receive brief verification; unfamiliar concepts receive an explanation and example before an MCQ. Wrong or uncertain responses trigger feedback and a smaller question; no automatic advancement from length or keyword count. Release when required decisions have usable resolutions or the learner explicitly ends learning. Ending learning lets AI fill unresolved decisions and clearly marks them as AI decisions.

Partial Assist starts with an AI-proposed plan and selects a bounded set of knowledge gaps for discussion. Independent settled components may proceed; components awaiting a user decision remain blocked. This requires component-level execution permissions, not merely reusing Lead's task-wide lock.

Direct helping plans and implements without teaching questions or learner credit from agent work.

## 6. Enforce permissions and expose the plan in Classroom

Keep the existing Rust write/action guards, then derive permissions from persisted orchestration state. Preserve operational approvals. Release the same task with a structured handoff containing final decisions, constraints and unresolved assumptions; never treat discussion text as instructions that override these guards.

Extend Classroom with concept/decision progress, a concrete plan summary, four options and custom input, feedback, clarification/uncertainty controls, retry and End learning. Associate submissions with question IDs and plan revisions. Preserve existing saved discussions and drafts through an explicit migration/compatibility path. The main chat continues to link to Classroom.

## 7. Replace answer-excerpt skill updates with task contributions

Move new learning records to transactional storage through a versioned migration. Preserve existing profiles as legacy estimates with their provenance, rather than inventing task evidence for old answer-based entries. Keep familiarity, proficiency and evidence strength distinct. Do not label model agreement as calibrated confidence.

Upsert one contribution per user/task/skill and consolidate discussion within that record. Record only concepts the learner engaged with, including support received and assisted versus independent outcomes. Skipped concepts and agent-written code earn no learner credit. Repeated submissions do not add familiarity repeatedly. Save partial contributions even when the user ends learning early; track implementation completion separately.

Do not store raw answers in the new skill history. Ordinary chat already retains conversations; changing chat retention is a separate decision. Keep compact current skill summaries and paginated recent contributions; archive older task records. Archiving bounds active reads but does not make all historical storage constant-sized. Deleting individual history would require an explicit retention policy.

## Build order and acceptance

1. **Intake fixes:** regressions for negation, feature durations, corrections and operational replies; shared chat/form policy still passes.
2. **Contracts, catalogue and persistence:** migrations, ownership, restart recovery, revision conflicts and deduplication work before enabling new assessments.
3. **One complete Lead journey:** structured regression plan, context-complete MCQs, misconception feedback, uncertainty/clarification handling, visible decisions, skip and same-task handoff. Demonstrate a second unrelated topic so TTL-specific success is insufficient.
4. **Task contribution history and Classroom:** integrate structured UI and evidence; no learner credit for model output, exposed answers, tests or unengaged concepts. Assistance changes the evidence interpretation.
5. **Distinct Partial Assist:** prebuilt plan, selected gaps, component-level blocking and credit attribution. Exercise direct/urgent paths alongside it.
6. **Release verification:** held-out question/rubric review plus live chat and Tasks journeys, two users/tasks, stale answers, provider failure, restart and dispatch retry. Report teaching-quality evaluation separately from API/test success.

Keep the new flow behind a versioned feature flag while these journeys are completed. Avoid mixing new lessons with the legacy two-stage state machine. No rewrite of Loka's runner or coding-harness adapters is needed.
