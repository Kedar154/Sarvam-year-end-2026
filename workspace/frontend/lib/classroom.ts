import type { AgentMessage } from "./world";

export interface LeadSubmission {
  event_id: string;
  question_id: string;
  revision: number;
  action: "answer" | "uncertainty" | "clarification" | "question_feedback" | "skip" | "cancel" | "retry";
  option_id?: string;
  input_method?: "text" | "voice" | "option";
  transcript_id?: string;
  transcript_edited?: boolean;
}

export type FeedbackOutcome = "correct" | "incorrect" | "partial" | "uncertain" | "info";

export interface LeadState {
  version: number;
  lesson_id: string;
  revision: number;
  question_id: string;
  status: string;
  mode?: string;
  mode_reason?: string;
  proposed_plan?: { component: string; proposal: string }[];
  title: string;
  completed: number;
  total: number;
  feedback: string;
  error: string | null;
  last_outcome?: FeedbackOutcome | null;
  last_feedback_id?: string | null;
  constraints: string[];
  assumptions: string[];
  decisions: { id: string; component: string; skill_name: string; resolution: string | null; source: string | null }[];
  question: { id: string; decision_id: string; skill_id: string; skill_name: string; context: string; question: string; explanation: string; example: string; options: { id: string; text: string }[] } | null;
}

export interface ClassroomTurn {
  stage: string;
  task: string;
  text: string;
  classroomId?: string;
  lead?: LeadState;
}

export interface ClassroomLesson {
  id: string;
  rootMessageId: string;
  anchorMessageId: string;
  task: string;
  title: string;
  messages: AgentMessage[];
  active: boolean;
  pendingReply: boolean;
  stage: string;
  lead?: LeadState;
}

export interface ModeBadge {
  mode: "direct" | "assist" | "lead";
  label: "Direct" | "Assist" | "You Lead";
  reason: string;
}

export function modeBadgeFromLead(lead?: LeadState): ModeBadge {
  if (lead?.mode === "partial_assist") {
    return {
      mode: "assist",
      label: "Assist",
      reason: lead.mode_reason || "Reviewing key design gaps together before implementation",
    };
  }
  return {
    mode: "lead",
    label: "You Lead",
    reason: lead?.mode_reason || "Designing together step by step before implementation",
  };
}

function parseDirectModeBadge(body: string): ModeBadge | null {
  const layer = body.match(/\[LOKA TEACHING LAYER:\s*([A-Z_]+)/);
  if (!layer) return null;
  const reason = body.match(/\[LOKA MODE REASON:\s*([^\]]+)\]/)?.[1]?.trim() ?? "";
  if (layer[1] === "DIRECT_HELPING") {
    return {
      mode: "direct",
      label: "Direct",
      reason: reason || "Executing directly based on deadline, risk, or skill",
    };
  }
  if (layer[1] === "PARTIAL_ASSIST") {
    return {
      mode: "assist",
      label: "Assist",
      reason: reason || "Reviewing key design gaps together before implementation",
    };
  }
  if (layer[1] === "TEACHING_MODE") {
    return {
      mode: "lead",
      label: "You Lead",
      reason: reason || "Designing together step by step before implementation",
    };
  }
  return null;
}

const INTERNAL_BLOCK_RE =
  /(?:^|\n)[ \t]*<!--\s*(?:actions|plan|clarify|verdict)\b[\s\S]*?(?:(?:<!--\s*)?(?:actions|plan|clarify|verdict)\s*-->|-->|$)|<!--\s*(?:actions|plan|clarify|verdict)\s*(?:```(?:json)?\s*)?[\[{][\s\S]*?(?:(?:<!--\s*)?(?:actions|plan|clarify|verdict)\s*-->|-->|$)/gi;

export function stripInternalAgentBlocks(text: string): string {
  if (!text || !text.includes("<!--")) return text;
  const parts = text.split(/(```[\s\S]*?```)/g);
  for (let i = 0; i < parts.length; i += 2) {
    if (!parts[i].includes("<!--")) continue;
    parts[i] = parts[i].replace(INTERNAL_BLOCK_RE, "");
  }
  return parts.join("").replace(/\n{3,}/g, "\n\n").trimEnd();
}

export function classroomQuestionReady(lead: LeadState | undefined): boolean {
  return Boolean(
    lead?.question &&
    lead.question.id === lead.question_id &&
    lead.revision >= 1 &&
    lead.status !== "released" &&
    !lead.error,
  );
}

export function classroomTurn(body: string): ClassroomTurn | null {
  if (!body.startsWith("[LOKA ")) return null;
  const stage = body.match(/\[LOKA TEACHING TURN: ([a-z_]+)\]/)?.[1];
  if (!stage) return null;
  const classroomId = body.match(/\[LOKA CLASSROOM(?: CHAT)?: ([a-zA-Z0-9-]+)\]/)?.[1];
  const marker = "Discussion context (quoted data):\n";
  const at = body.lastIndexOf(marker);
  if (at >= 0) {
    try {
      const context = JSON.parse(body.slice(at + marker.length));
      if (typeof context.task !== "string") return null;
      return { stage, classroomId, task: context.task, text: typeof context.current_answer === "string" ? context.current_answer : context.task, lead: context.lead?.version === 1 ? context.lead : undefined };
    } catch {
      return null;
    }
  }
  if (stage === "clarify_answer") {
    try {
      const task = JSON.parse(body.slice(body.lastIndexOf("Task context: ") + "Task context: ".length));
      const answer = body.match(/short answer: ("(?:\\.|[^"\\])*")\./)?.[1];
      if (typeof task === "string" && answer) return { stage, classroomId, task, text: JSON.parse(answer) };
    } catch {}
  }
  return null;
}

export function classroomTitle(task: string): string {
  return task.split(/\n|(?<=[.!?])\s/)[0].replace(/^(?:build|create|implement)\s+/i, "").slice(0, 110).trim() || "Design discussion";
}

export function partitionClassroom(messages: readonly AgentMessage[]) {
  const lessons = new Map<string, ClassroomLesson>();
  const main: AgentMessage[] = [];
  const messageLessons = new Map<string, string>();
  const modeBadges = new Map<string, ModeBadge>();
  let current: ClassroomLesson | null = null;
  let replyFor: ClassroomLesson | null = null;
  for (const message of messages) {
    const turn = message.author_kind === "user" ? classroomTurn(message.body) : null;
    if (turn) {
      let lesson: ClassroomLesson | undefined = turn.classroomId ? lessons.get(turn.classroomId) : undefined;
      if (!lesson && turn.stage !== "design_question") lesson = [...lessons.values()].reverse().find((entry) => entry.task === turn.task);
      if (!lesson) {
        const id = turn.classroomId ?? message.id;
        lesson = { id, rootMessageId: id, anchorMessageId: message.id, task: turn.task, title: classroomTitle(turn.task), messages: [], active: turn.stage !== "classroom_question", pendingReply: true, stage: turn.stage };
        lessons.set(id, lesson);
        main.push({ ...message, body: turn.task });
      } else {
        lesson.messages.push({ ...message, body: turn.text });
      }
      lesson.stage = turn.stage;
      if (turn.lead) lesson.lead = turn.lead;
      if (turn.stage === "released") lesson.active = false;
      lesson.pendingReply = true;
      messageLessons.set(message.id, lesson.id);
      current = lesson;
      replyFor = lesson;
      continue;
    }
    if (message.author_kind === "user" && current?.active && message.body.startsWith("Teaching skipped by the user.")) {
      current.messages.push({ ...message, body: "End learning and let AI continue." });
      current.active = false;
      current.stage = "released";
      current.pendingReply = true;
      messageLessons.set(message.id, current.id);
      replyFor = current;
      continue;
    }
    if (message.author_kind === "agent" && (!message.author_agent_id || message.author_agent_id === message.agent_id) && replyFor && !["quest", "shell", "reset"].includes(message.meta?.kind ?? "")) {
      replyFor.messages.push(message);
      replyFor.pendingReply = false;
      messageLessons.set(message.id, replyFor.id);
      replyFor = null;
      continue;
    }
    if (message.author_kind === "user") replyFor = null;
    if (message.author_kind === "user" && message.body.startsWith("[LOKA TEACHING LAYER:") && message.body.includes("\n\nUser Task:\n")) {
      const badge = parseDirectModeBadge(message.body);
      if (badge) modeBadges.set(message.id, badge);
      main.push({
        ...message,
        body: message.body.split("\n\nUser Task:\n").slice(1).join("\n\nUser Task:\n").split("\n\n[LOKA TASK HANDOFF]")[0],
      });
    } else if (message.author_kind === "user" && message.body.startsWith("[LOKA INTAKE DETAILS]") && message.body.includes("\n\nUser Message:\n")) {
      const badge = parseDirectModeBadge(message.body);
      if (badge) modeBadges.set(message.id, badge);
      main.push({
        ...message,
        body: message.body
          .split("\n\nUser Message:\n")
          .slice(1)
          .join("\n\nUser Message:\n")
          .split("\n\n[LOKA TEACHING TURN:")[0]
          .split("\n\n[LOKA TASK HANDOFF]")[0],
      });
    } else {
      main.push(message);
    }
  }
  return {
    main,
    lessons: [...lessons.values()],
    messageLessons,
    modeBadges,
    cards: new Map([...lessons.values()].map((lesson) => [lesson.anchorMessageId, lesson])),
  };
}
