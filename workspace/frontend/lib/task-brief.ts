function object(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

export function taskHandoffText(note: string): string {
  const prefixes = ["Final Classroom plan. Preserve all original constraints.\n", "Classroom design discussion for this task:\n"];
  const prefix = prefixes.find((value) => note.startsWith(value));
  if (!prefix) return note;
  try {
    const payload = object(JSON.parse(note.slice(prefix.length)));
    if (!payload || typeof payload.task !== "string") return note;
    const plan = object(payload.plan);
    const entries = plan ? plan.decisions : payload.decisions;
    if (!Array.isArray(entries)) return note;
    const sections = ["Implementation brief", text(payload.task)];
    const decisions = entries.flatMap((entry) => {
      const decision = object(entry);
      if (!decision) return [];
      if (!plan) {
        const question = text(decision.question);
        const answer = text(decision.answer);
        return question && answer ? [`- ${question}\n  Decision: ${answer}`] : [];
      }
      const resolution = text(decision.resolution);
      const component = text(decision.component);
      const source = decision.source === "learner" ? "Learner decision" : "AI default";
      return resolution && component ? [`- ${component} (${source}): ${resolution}`] : [];
    });
    if (decisions.length) sections.push(`Agreed implementation:\n${decisions.join("\n")}`);
    for (const [key, title] of [["constraints", "Constraints"], ["assumptions", "Assumptions"]]) {
      const values = plan?.[key];
      const items = Array.isArray(values) ? values.map(text).filter(Boolean) : [];
      if (items.length) sections.push(`${title}:\n${items.map((item) => `- ${item}`).join("\n")}`);
    }
    return sections.filter(Boolean).join("\n\n");
  } catch {
    return note;
  }
}

export function taskHandoffPreview(note: string): string {
  const brief = taskHandoffText(note);
  const decisions = brief.startsWith("Implementation brief\n\n")
    ? brief.split("\n\n").find((section) => section.startsWith("Agreed implementation:\n"))
    : undefined;
  return (decisions ? decisions.slice("Agreed implementation:\n".length).replace(/^- /gm, "") : brief.replace(/^Implementation brief\n\n/, ""))
    .replace(/\s+/g, " ").trim();
}
