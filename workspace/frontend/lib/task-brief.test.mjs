import { test } from "node:test";
import assert from "node:assert/strict";
import { taskHandoffText, taskHandoffPreview } from "./task-brief.ts";

const prefix = "Final Classroom plan. Preserve all original constraints.\n";
const payload = {
  task: "Build a classifier. Do not install packages.",
  plan: {
    lesson_id: "internal-lesson",
    revision: 4,
    question_id: "internal-question",
    feedback: "Teaching feedback",
    decisions: [
      { component: "Preprocessing", resolution: "Normalize pixels to [0, 1].", source: "learner" },
      { component: "Verification", resolution: "Test prediction shape.", source: "ai" },
    ],
    constraints: ["Do not install packages."],
    assumptions: ["NumPy is installed."],
  },
};
const expected = "Implementation brief\n\nBuild a classifier. Do not install packages.\n\nAgreed implementation:\n- Preprocessing (Learner decision): Normalize pixels to [0, 1].\n- Verification (AI default): Test prediction shape.\n\nConstraints:\n- Do not install packages.\n\nAssumptions:\n- NumPy is installed.";

test("existing Classroom JSON becomes the agreed brief without internal metadata", () => {
  assert.equal(taskHandoffText(prefix + JSON.stringify(payload)), expected);
});

test("the card preview is readable for both old JSON and new briefs", () => {
  const preview = taskHandoffPreview(prefix + JSON.stringify(payload));
  assert.equal(preview, taskHandoffPreview(expected));
  assert.ok(preview.startsWith("Preprocessing (Learner decision):"));
  assert.ok(preview.includes("Normalize pixels to [0, 1]."));
  assert.ok(!preview.includes("\n"));
  assert.ok(!preview.includes("lesson_id"));
});

test("older question and answer handoffs become readable decisions", () => {
  const note = "Classroom design discussion for this task:\n" + JSON.stringify({
    task: "Build an importer.",
    decisions: [{ question: "When should validation happen?", answer: "Before writing each row." }],
  });
  assert.equal(taskHandoffText(note), "Implementation brief\n\nBuild an importer.\n\nAgreed implementation:\n- When should validation happen?\n  Decision: Before writing each row.");
});

test("ordinary notes, new briefs and malformed payloads remain unchanged", () => {
  for (const note of [expected, "Use the existing cache.", '{"task":"literal user JSON"}', prefix + "broken", prefix + "null", prefix + "[]", prefix + '{"task":"Build it","plan":{}}']) {
    assert.equal(taskHandoffText(note), note);
  }
});

test("unresolved decisions and unexpected metadata do not become plan text", () => {
  const value = structuredClone(payload);
  value.plan.decisions.push({ component: "Unresolved", resolution: null, source: null });
  value.plan.question = { options: ["Internal teaching choices"] };
  assert.equal(taskHandoffText(prefix + JSON.stringify(value)), expected);
});
