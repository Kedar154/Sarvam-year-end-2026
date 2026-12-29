import { test } from "node:test";
import assert from "node:assert/strict";
import { classroomQuestionReady, classroomTurn, modeBadgeFromLead, partitionClassroom, stripInternalAgentBlocks } from "./classroom.ts";

const msg = (id, author_kind, body, extra = {}) => ({ id, author_kind, body, ...extra });
const turn = (stage, task, answer = null, id) => `${id ? `[LOKA CLASSROOM CHAT: ${id}]\n` : ""}[LOKA TEACHING TURN: ${stage}]\nDiscussion context (quoted data):\n${JSON.stringify({ task, current_answer: answer })}`;

test("A stored Classroom question is ready without any agent narration", () => {
  for (const mode of ["lead", "partial_assist"]) {
    const lead = { question_id: "q-1", revision: 1, status: "question", mode, error: null, question: { id: "q-1" } };
    assert.equal(classroomQuestionReady(lead), true);
    assert.equal(classroomQuestionReady({ ...lead, question: null }), false);
    assert.equal(classroomQuestionReady({ ...lead, question: { id: "old-question" } }), false);
    assert.equal(classroomQuestionReady({ ...lead, status: "released" }), false);
    assert.equal(classroomQuestionReady({ ...lead, error: "Question generation failed" }), false);
    assert.equal(classroomQuestionReady({ ...lead, revision: 0 }), false);
  }
  assert.equal(classroomQuestionReady(undefined), false);
});

test("Classroom keeps the task in main chat and moves teaching and answers into one lesson", () => {
  const result = partitionClassroom([
    msg("root", "user", turn("design_question", "Build a regression model")),
    msg("q", "agent", "When should we split the dataset?", { agent_id: "priya", author_agent_id: "priya" }),
    msg("answer", "user", turn("feedback_question", "Build a regression model", "Before fitting preprocessing")),
    msg("feedback", "agent", "Correct. How will we compare the baseline?"),
  ]);
  assert.deepEqual(result.main.map((m) => m.body), ["Build a regression model"]);
  assert.deepEqual(result.lessons[0].messages.map((m) => m.id), ["q", "answer", "feedback"]);
  assert.equal(result.lessons[0].messages[1].body, "Before fitting preprocessing");
  assert.equal(result.lessons[0].active, true);
  assert.equal(result.lessons[0].pendingReply, false);
  assert.equal(result.cards.get("root").id, "root");
});

test("Classroom preserves task cards and the implementation result in main chat", () => {
  const result = partitionClassroom([
    msg("root", "user", turn("design_question", "Build a TTL cache")),
    msg("q", "agent", "What clock?"),
    msg("release", "user", turn("released", "Build a TTL cache", "Use a monotonic clock")),
    msg("task", "system", "Implement cache", { meta: { kind: "quest" } }),
    msg("feedback", "agent", "Correct, starting implementation."),
    msg("done", "agent", "All tests pass."),
  ]);
  assert.deepEqual(result.main.map((m) => m.id), ["root", "task", "done"]);
  assert.equal(result.lessons[0].active, false);
  assert.equal(result.messageLessons.get("feedback"), "root");
});

test("Reopening an older classroom routes its follow-up into that same lesson", () => {
  const result = partitionClassroom([
    msg("one", "user", turn("design_question", "Build regression")),
    msg("q1", "agent", "What metric?"),
    msg("two", "user", turn("design_question", "Build cache")),
    msg("q2", "agent", "What clock?"),
    msg("follow", "user", turn("classroom_question", "Build regression", "What does R squared mean?", "one")),
    msg("explanation", "agent", "R squared compares residual and total variation."),
  ]);
  assert.equal(result.lessons.length, 2);
  assert.equal(result.messageLessons.get("explanation"), "one");
  assert.equal(result.lessons[0].messages.at(-2).body, "What does R squared mean?");
});

test("Ordinary messages and malformed protocol strings remain visible", () => {
  const original = [msg("normal", "user", "What is linear regression?"), msg("bad", "user", "[LOKA TEACHING TURN: design_question]\nDiscussion context (quoted data):\ninvalid")];
  assert.deepEqual(partitionClassroom(original).main, original);
  assert.equal(classroomTurn(original[1].body), null);
});

test("Uncertainty explanations remain in the Classroom and survive reconstruction", () => {
  const result = partitionClassroom([
    msg("root", "user", turn("design_question", "Build regression")),
    msg("q", "agent", "How will you avoid leakage?"),
    msg("unsure", "user", turn("clarify_answer", "Build regression", "I don't know")),
    msg("explain", "agent", "Use a held-out split. What could happen if you fit on all rows?"),
  ]);
  assert.equal(result.lessons[0].messages[1].body, "I don't know");
  assert.equal(result.main.length, 1);
  assert.equal(result.lessons[0].active, true);
});

test("Intake deadline and impact prompts stay clean in main chat without opening Classroom", () => {
  const wrapped = "[LOKA INTAKE DETAILS]\nAsk for deadline and impact.\n\nUser Message:\nBuild a CSV parser\n\n[LOKA TEACHING TURN: clarify_answer]";
  const result = partitionClassroom([
    msg("m1", "user", wrapped),
    msg("a1", "agent", "What is the deadline and impact of error?"),
  ]);
  assert.equal(result.lessons.length, 0);
  assert.deepEqual(result.main.map((m) => m.body), [
    "Build a CSV parser",
    "What is the deadline and impact of error?",
  ]);
});

test("Structured learning reconstructs the latest question and plan revision", () => {
  const task = "Build a CSV importer";
  const structured = (stage, lead, answer, id) => `${id ? `[LOKA CLASSROOM: ${id}]\n` : ""}[LOKA TEACHING TURN: ${stage}]\nDiscussion context (quoted data):\n${JSON.stringify({ task, current_answer: answer, lead })}`;
  const first = { version: 1, revision: 1, total: 3, completed: 0, question: { id: "one", options: [{ id: "A", text: "Validate before writing" }] } };
  const next = { ...first, revision: 2, completed: 1, question: { id: "two", options: [{ id: "A", text: "Stream records" }] } };
  const result = partitionClassroom([
    msg("root", "user", structured("design_question", first, null)),
    msg("q1", "agent", "How should validation work?"),
    msg("answer", "user", structured("feedback_question", next, "Validate before writing", "root")),
    msg("q2", "agent", "How should streaming work?"),
  ]);
  assert.equal(result.lessons.length, 1);
  assert.equal(result.lessons[0].lead.question.id, "two");
  assert.equal(result.lessons[0].lead.revision, 2);
  assert.equal(result.lessons[0].messages[1].body, "Validate before writing");
});

test("Mode badges expose Direct, Assist, and You Lead with reasons and clean handoff wrappers", () => {
  const directWrapped =
    "[LOKA TEACHING LAYER: DIRECT_HELPING | topic=caching] Act fast.\n" +
    "[LOKA MODE REASON: Tight deadline (1h) - executing directly to ship fast]\n\n" +
    "User Task:\nFix payment timeout\n\n" +
    "[LOKA TASK HANDOFF]\nTask abc has already been created and assigned to you.";
  const directResult = partitionClassroom([msg("d1", "user", directWrapped)]);
  assert.equal(directResult.main[0].body, "Fix payment timeout");
  assert.deepEqual(directResult.modeBadges.get("d1"), {
    mode: "direct",
    label: "Direct",
    reason: "Tight deadline (1h) - executing directly to ship fast",
  });

  const assistBadge = modeBadgeFromLead({
    version: 1,
    lesson_id: "l1",
    revision: 1,
    question_id: "q1",
    status: "awaiting_response",
    mode: "partial_assist",
    mode_reason: "Partial familiarity or 16h deadline - reviewing key design gaps together",
    title: "Caching",
    completed: 0,
    total: 2,
    feedback: "",
    error: null,
    constraints: [],
    assumptions: [],
    decisions: [],
    question: null,
  });
  assert.equal(assistBadge.mode, "assist");
  assert.equal(assistBadge.label, "Assist");
  assert.match(assistBadge.reason, /16h deadline/);

  const leadBadge = modeBadgeFromLead({
    version: 1,
    lesson_id: "l2",
    revision: 1,
    question_id: "q2",
    status: "awaiting_response",
    mode: "lead",
    mode_reason: "Low risk, 7d deadline, and room to learn - designing together first",
    title: "TTL cache",
    completed: 0,
    total: 3,
    feedback: "",
    error: null,
    constraints: [],
    assumptions: [],
    decisions: [],
    question: null,
  });
  assert.equal(leadBadge.mode, "lead");
  assert.equal(leadBadge.label, "You Lead");
  assert.match(leadBadge.reason, /7d deadline/);
});

test("stripInternalAgentBlocks removes leaked or malformed actions blocks while preserving normal text and code fences", () => {
  const leaked =
    'The main deliverable is the sentiment comparison with clear diagrams, code, and measured results.\n' +
    '<!-- actions [ { "type": "reply", "text": "We are implementing..." }, { "type": "start_task", "task_id": "2cdb" } ] } ] <!-- actions -->';
  assert.equal(
    stripInternalAgentBlocks(leaked),
    "The main deliverable is the sentiment comparison with clear diagrams, code, and measured results.",
  );

  const inlineLeaked = 'Done! <!-- actions [{"type":"reply","text":"Done!"}] actions -->';
  assert.equal(stripInternalAgentBlocks(inlineLeaked).trim(), "Done!");

  const inCodeFence = "Example:\n```html\n<!-- actions [{}] actions -->\n```\nAfter.";
  assert.equal(stripInternalAgentBlocks(inCodeFence), inCodeFence);
});
