def implementation_brief(task: str, plan: dict | None = None, answers: list | None = None) -> str:
    sections = ["Implementation brief", task.strip()]
    decisions = []
    if plan:
        for decision in plan.get("decisions", []):
            resolution = (decision.get("resolution") or "").strip()
            if resolution:
                source = "Learner decision" if decision.get("source") == "learner" else "AI default"
                decisions.append(f"- {decision['component']} ({source}): {resolution}")
    else:
        for answer in answers or []:
            decisions.append(f"- {answer['question'].strip()}\n  Decision: {answer['answer'].strip()}")
    if decisions:
        sections.append("Agreed implementation:\n" + "\n".join(decisions))
    for key, title in (("constraints", "Constraints"), ("assumptions", "Assumptions")):
        items = (plan or {}).get(key) or []
        if items:
            sections.append(title + ":\n" + "\n".join(f"- {item}" for item in items))
    return "\n\n".join(section for section in sections if section)
