from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from knowledge_graph import (
    CONCEPT_NODES,
    SYNTHESIS_VALIDATOR_VERSION,
    build_knowledge_graph_payload,
    infer_parent_subtopic,
    resolve_concept_id,
)


class TeachingFlowStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS teaching_flows (scope TEXT PRIMARY KEY, data TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS lead_events (scope TEXT NOT NULL, event_id TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY(scope, event_id))")
            db.execute("CREATE TABLE IF NOT EXISTS lead_contributions (user_id TEXT NOT NULL, lesson_id TEXT NOT NULL, skill_id TEXT NOT NULL, data TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(user_id, lesson_id, skill_id))")
            db.execute("CREATE TABLE IF NOT EXISTS lead_catalogue (skill_id TEXT PRIMARY KEY, name TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS lead_outbox (scope TEXT NOT NULL, event_id TEXT NOT NULL, revision INTEGER NOT NULL, data TEXT NOT NULL, PRIMARY KEY(scope, event_id))")
            db.execute(
                "CREATE TABLE IF NOT EXISTS voice_transcripts ("
                "transcript_id TEXT PRIMARY KEY, "
                "owner_id TEXT NOT NULL, "
                "lesson_id TEXT NOT NULL, "
                "question_id TEXT NOT NULL, "
                "revision INTEGER NOT NULL, "
                "capture_id TEXT NOT NULL, "
                "text TEXT NOT NULL, "
                "language_code TEXT, "
                "mode TEXT NOT NULL, "
                "partial INTEGER NOT NULL DEFAULT 0, "
                "created_at TEXT NOT NULL, "
                "expires_at TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS concept_nodes ("
                "user_id TEXT NOT NULL, concept_id TEXT NOT NULL, name TEXT NOT NULL, "
                "parent_id TEXT, description TEXT DEFAULT '', created_at TEXT NOT NULL, "
                "PRIMARY KEY(user_id, concept_id))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS concept_logs ("
                "id INTEGER PRIMARY KEY, event_key TEXT UNIQUE, user_id TEXT NOT NULL, concept_id TEXT NOT NULL, "
                "task_id TEXT, task_title TEXT DEFAULT '', decision_id TEXT DEFAULT '', mode TEXT DEFAULT 'lead', "
                "attempt INTEGER DEFAULT 1, accepted INTEGER DEFAULT 0, assistance_level TEXT DEFAULT 'none', "
                "attribution TEXT NOT NULL, pending_retry INTEGER DEFAULT 0, question TEXT DEFAULT '', "
                "user_answer TEXT DEFAULT '', objective TEXT DEFAULT '', feedback TEXT DEFAULT '', created_at TEXT NOT NULL)"
            )
            cols = {row[1] for row in db.execute("PRAGMA table_info(concept_logs)").fetchall()}
            if "assistance_level" not in cols:
                db.execute("ALTER TABLE concept_logs ADD COLUMN assistance_level TEXT DEFAULT 'none'")
            db.execute(
                "CREATE TABLE IF NOT EXISTS concept_summaries ("
                "user_id TEXT NOT NULL, concept_id TEXT NOT NULL, log_count INTEGER NOT NULL, "
                "what_user_knows TEXT NOT NULL, what_user_mistakes TEXT NOT NULL, "
                "source TEXT NOT NULL, validator_version TEXT NOT NULL DEFAULT 'v1', updated_at TEXT NOT NULL, "
                "PRIMARY KEY(user_id, concept_id))"
            )
            summary_cols = {row[1] for row in db.execute("PRAGMA table_info(concept_summaries)").fetchall()}
            if "validator_version" not in summary_cols:
                db.execute("ALTER TABLE concept_summaries ADD COLUMN validator_version TEXT NOT NULL DEFAULT 'v1'")
            db.execute("CREATE TABLE IF NOT EXISTS github_scans (user_id TEXT PRIMARY KEY, scan_id TEXT NOT NULL, data TEXT NOT NULL)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS provisional_evidence ("
                "user_id TEXT NOT NULL, concept_id TEXT NOT NULL, login TEXT NOT NULL, evidence TEXT NOT NULL, "
                "accepted_at TEXT NOT NULL, PRIMARY KEY(user_id, concept_id))"
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_ws_concept_logs ON concept_logs (user_id, concept_id, created_at)")
        path.chmod(0o600)

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def get(self, scope: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT data FROM teaching_flows WHERE scope = ?", (scope,)).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, scope: str, flow: dict, *, event_id: str | None = None, event_data: dict | None = None) -> None:
        with self.connect() as db:
            db.execute("INSERT INTO teaching_flows VALUES (?, ?) ON CONFLICT(scope) DO UPDATE SET data = excluded.data", (scope, json.dumps(flow)))
            lead = flow.get("lead")
            if lead and flow.get("root_message_id"):
                db.execute("INSERT INTO teaching_flows VALUES (?, ?) ON CONFLICT(scope) DO UPDATE SET data = excluded.data", (f"lesson:{flow['root_message_id']}", json.dumps(flow)))
            if lead and lead.get("plan"):
                for item in lead["plan"]["decisions"]:
                    db.execute("INSERT INTO lead_catalogue VALUES (?, ?) ON CONFLICT(skill_id) DO NOTHING", (item["skill_id"], item["skill_name"]))
                if not flow.get("test_run"):
                    for skill_id, contribution in lead["contributions"].items():
                        db.execute("INSERT INTO lead_contributions VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, lesson_id, skill_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at", (flow["user_id"], lead["lesson_id"], skill_id, json.dumps(contribution), datetime.now(timezone.utc).isoformat()))
                    for ev in lead.get("concept_events") or []:
                        cid = resolve_concept_id(str(ev.get("concept_id") or ev.get("skill_id") or ""), str(ev.get("skill_name") or ""))
                        if cid not in CONCEPT_NODES:
                            parent_sub = infer_parent_subtopic(cid, str(ev.get("skill_name") or ""), str(flow.get("task") or ""))
                            db.execute(
                                "INSERT INTO concept_nodes (user_id, concept_id, name, parent_id, description, created_at) "
                                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(user_id, concept_id) DO NOTHING",
                                (
                                    flow["user_id"],
                                    cid,
                                    str(ev.get("skill_name") or cid.replace("_", " ").title()),
                                    parent_sub,
                                    str(ev.get("objective") or "")[:300],
                                    datetime.now(timezone.utc).isoformat(),
                                ),
                            )
                        db.execute(
                            "INSERT OR IGNORE INTO concept_logs ("
                            "event_key, user_id, concept_id, task_id, task_title, decision_id, mode, attempt, "
                            "accepted, assistance_level, attribution, pending_retry, question, user_answer, objective, feedback, created_at"
                            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (
                                str(ev.get("event_key") or f"{lead['lesson_id']}:{ev.get('decision_id')}:{ev.get('attempt')}:{ev.get('attribution')}"),
                                flow["user_id"],
                                cid,
                                flow.get("task_id"),
                                str(ev.get("task_title") or (lead.get("plan") or {}).get("title") or "")[:200],
                                str(ev.get("decision_id") or "")[:100],
                                str(ev.get("mode") or lead.get("mode") or "lead")[:32],
                                max(0, int(ev.get("attempt") or 0)),
                                1 if ev.get("accepted") else 0,
                                str(ev.get("assistance_level") or "none")[:32],
                                str(ev.get("attribution") or "ai"),
                                1 if ev.get("pending_retry") else 0,
                                str(ev.get("question") or "")[:600],
                                str(ev.get("user_answer") or "")[:1000],
                                str(ev.get("objective") or "")[:400],
                                str(ev.get("feedback") or "")[:800],
                                str(ev.get("created_at") or datetime.now(timezone.utc).isoformat()),
                            ),
                        )
            if event_id:
                db.execute("INSERT INTO lead_events VALUES (?, ?, ?)", (scope, event_id, json.dumps(event_data)))

    def event(self, scope: str, event_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT data FROM lead_events WHERE scope=? AND event_id=?", (scope, event_id)).fetchone()
        return json.loads(row[0]) if row else None

    def reserve(self, scope: str, event_id: str, revision: int, data: dict) -> None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT data FROM teaching_flows WHERE scope=?", (scope,)).fetchone()
            if not current or json.loads(current[0]).get("lead", {}).get("revision") != revision:
                raise ValueError("This question has changed. Refresh Classroom before answering.")
            pending = db.execute("SELECT 1 FROM lead_outbox o LEFT JOIN lead_events e ON o.scope=e.scope AND o.event_id=e.event_id WHERE o.scope=? AND e.event_id IS NULL", (scope,)).fetchone()
            if pending:
                raise ValueError("An earlier answer is still being delivered. Retry that same answer before sending another.")
            db.execute("INSERT INTO lead_outbox VALUES (?, ?, ?, ?)", (scope, event_id, revision, json.dumps(data)))

    def pending(self, scope: str, event_id: str) -> dict | None:
        with self.connect() as db:
            row = db.execute("SELECT data FROM lead_outbox WHERE scope=? AND event_id=?", (scope, event_id)).fetchone()
        return json.loads(row[0]) if row else None

    def abandon(self, scope: str, event_id: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM lead_outbox WHERE scope=? AND event_id=?", (scope, event_id))

    def catalogue(self) -> list:
        with self.connect() as db:
            return [{"skill_id": row[0], "name": row[1]} for row in db.execute("SELECT skill_id, name FROM lead_catalogue ORDER BY skill_id LIMIT 200")]

    def contributions(self, user_id: str, limit: int = 30, offset: int = 0) -> list:
        with self.connect() as db:
            return [{"lesson_id": row[0], **json.loads(row[1]), "updated_at": row[2]} for row in db.execute("SELECT lesson_id, data, updated_at FROM lead_contributions WHERE user_id=? ORDER BY updated_at DESC, lesson_id, skill_id LIMIT ? OFFSET ?", (user_id, limit, offset))]

    def skill_summary(self, user_id: str) -> dict:
        summary = {}
        with self.connect() as db:
            rows = db.execute("SELECT skill_id, data FROM lead_contributions WHERE user_id=?", (user_id,)).fetchall()
        for skill_id, raw in rows:
            item = summary.setdefault(
                skill_id,
                {
                    "tasks_practiced": 0,
                    "independent_successes": 0,
                    "assisted_successes": 0,
                    "learning_exposures": 0,
                    "needs_practice": 0,
                },
            )
            item["tasks_practiced"] += 1
            outcome = json.loads(raw)["outcome"]
            key = {
                "independent_success": "independent_successes",
                "assisted_success": "assisted_successes",
                "learning_exposure": "learning_exposures",
                "needs_practice": "needs_practice",
            }.get(outcome, "needs_practice")
            item[key] += 1
        return summary

    def save_transcript(
        self,
        *,
        transcript_id: str,
        owner_id: str,
        lesson_id: str,
        question_id: str,
        revision: int,
        capture_id: str,
        text: str,
        language_code: str | None,
        mode: str,
        partial: bool,
        ttl_seconds: int,
    ) -> dict:
        now = datetime.now(timezone.utc)
        created_at = now.isoformat()
        expires_at = (now + timedelta(seconds=ttl_seconds)).isoformat()
        with self.connect() as db:
            db.execute("DELETE FROM voice_transcripts WHERE expires_at <= ?", (created_at,))
            db.execute(
                "INSERT INTO voice_transcripts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    transcript_id,
                    owner_id,
                    lesson_id,
                    question_id,
                    revision,
                    capture_id,
                    text,
                    language_code,
                    mode,
                    1 if partial else 0,
                    created_at,
                    expires_at,
                ),
            )
        return {
            "transcript_id": transcript_id,
            "owner_id": owner_id,
            "lesson_id": lesson_id,
            "question_id": question_id,
            "revision": revision,
            "capture_id": capture_id,
            "text": text,
            "language_code": language_code,
            "mode": mode,
            "partial": partial,
            "created_at": created_at,
            "expires_at": expires_at,
        }

    def get_transcript(self, transcript_id: str) -> dict | None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as db:
            db.execute("DELETE FROM voice_transcripts WHERE expires_at <= ?", (now,))
            row = db.execute(
                "SELECT transcript_id, owner_id, lesson_id, question_id, revision, capture_id, text, language_code, mode, partial, created_at, expires_at "
                "FROM voice_transcripts WHERE transcript_id = ?",
                (transcript_id,),
            ).fetchone()
        if not row:
            return None
        return {
            "transcript_id": row[0],
            "owner_id": row[1],
            "lesson_id": row[2],
            "question_id": row[3],
            "revision": row[4],
            "capture_id": row[5],
            "text": row[6],
            "language_code": row[7],
            "mode": row[8],
            "partial": bool(row[9]),
            "created_at": row[10],
            "expires_at": row[11],
        }

    def get_concept_logs(self, user_id: str, concept_id: str | None = None) -> dict[str, list[dict]]:
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            if concept_id is not None:
                rows = db.execute(
                    "SELECT * FROM concept_logs WHERE user_id = ? AND concept_id = ? ORDER BY created_at ASC, id ASC",
                    (user_id, concept_id),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM concept_logs WHERE user_id = ? ORDER BY created_at ASC, id ASC",
                    (user_id,),
                ).fetchall()
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            item = dict(row)
            item["accepted"] = bool(item.get("accepted"))
            item["pending_retry"] = bool(item.get("pending_retry"))
            grouped.setdefault(str(item["concept_id"]), []).append(item)
        return grouped

    def get_custom_concepts(self, user_id: str) -> dict[str, dict]:
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT concept_id, name, parent_id, description, created_at FROM concept_nodes WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        return {
            str(r["concept_id"]): {
                "id": str(r["concept_id"]),
                "name": str(r["name"]),
                "parent_id": r["parent_id"],
                "description": str(r["description"] or ""),
                "created_at": str(r["created_at"]),
            }
            for r in rows
        }

    def save_concept_summary(
        self,
        user_id: str,
        concept_id: str,
        *,
        log_count: int,
        what_user_knows: str,
        what_user_mistakes: str,
        source: str = "sarvam_105b",
        validator_version: str = SYNTHESIS_VALIDATOR_VERSION,
    ) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO concept_summaries "
                "(user_id, concept_id, log_count, what_user_knows, what_user_mistakes, source, validator_version, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id, concept_id) DO UPDATE SET "
                "log_count = excluded.log_count, what_user_knows = excluded.what_user_knows, "
                "what_user_mistakes = excluded.what_user_mistakes, source = excluded.source, "
                "validator_version = excluded.validator_version, updated_at = excluded.updated_at",
                (
                    user_id,
                    resolve_concept_id(concept_id),
                    int(log_count),
                    what_user_knows[:900],
                    what_user_mistakes[:900],
                    str(source)[:40],
                    str(validator_version or SYNTHESIS_VALIDATOR_VERSION)[:40],
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def get_concept_summaries(self, user_id: str) -> dict[str, dict]:
        with self.connect() as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT concept_id, log_count, what_user_knows, what_user_mistakes, source, validator_version, updated_at "
                "FROM concept_summaries WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        return {str(r["concept_id"]): dict(r) for r in rows}

    def concept_history(self, user_id: str, concept_id: str, limit: int = 8, offset: int = 0) -> dict:
        nodes = {node["id"]: node for node in self.knowledge_graph(user_id)["nodes"]}
        if concept_id not in nodes:
            return {"entries": [], "total": 0}
        ids = set()
        pending = [concept_id]
        while pending:
            current = pending.pop()
            if current in ids:
                continue
            ids.add(current)
            pending.extend(nodes[current]["children"])
        logs = [entry for cid, entries in self.get_concept_logs(user_id).items() if cid in ids for entry in entries]
        logs.sort(key=lambda entry: (str(entry.get("created_at") or ""), int(entry.get("id") or 0)), reverse=True)
        return {"entries": logs[offset:offset + limit], "total": len(logs)}

    def save_github_scan(self, user_id: str, scan_id: str, scan: dict) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO github_scans VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET scan_id=excluded.scan_id, data=excluded.data",
                (user_id, scan_id, json.dumps(scan)),
            )

    def accept_github_skills(self, user_id: str, scan_id: str, concept_ids: list[str]) -> list[str]:
        """Store chosen proposals from the person's latest scan. Never writes concept_logs, so mastery and Elo cannot move."""
        with self.connect() as db:
            row = db.execute("SELECT data FROM github_scans WHERE user_id=? AND scan_id=?", (user_id, scan_id)).fetchone()
            if not row:
                raise LookupError("That scan has expired. Scan your profile again.")
            scan = json.loads(row[0])
            proposed = {skill["concept_id"]: skill for skill in scan["skills"]}
            chosen = list(dict.fromkeys(concept_ids))
            if any(concept_id not in proposed for concept_id in chosen):
                raise ValueError("Choose only skills proposed by your latest scan.")
            now = datetime.now(timezone.utc).isoformat()
            for concept_id in chosen:
                db.execute(
                    "INSERT INTO provisional_evidence VALUES (?, ?, ?, ?, ?) ON CONFLICT(user_id, concept_id) DO UPDATE SET "
                    "login=excluded.login, evidence=excluded.evidence, accepted_at=excluded.accepted_at",
                    (user_id, concept_id, scan["login"], json.dumps(proposed[concept_id]["evidence"]), now),
                )
        return chosen

    def remove_provisional_evidence(self, user_id: str, concept_id: str) -> bool:
        with self.connect() as db:
            return db.execute("DELETE FROM provisional_evidence WHERE user_id=? AND concept_id=?", (user_id, concept_id)).rowcount > 0

    def provisional_evidence(self, user_id: str) -> dict[str, dict]:
        with self.connect() as db:
            rows = db.execute("SELECT concept_id, login, evidence, accepted_at FROM provisional_evidence WHERE user_id=?", (user_id,)).fetchall()
        return {row[0]: {"source": "github", "login": row[1], "links": json.loads(row[2]), "accepted_at": row[3]} for row in rows}

    def knowledge_graph(self, user_id: str) -> dict:
        graph = build_knowledge_graph_payload(
            self.get_concept_logs(user_id),
            self.get_custom_concepts(user_id),
            self.get_concept_summaries(user_id),
        )
        provisional = self.provisional_evidence(user_id)
        nodes = {node["id"]: node for node in graph["nodes"]}
        for node in graph["nodes"]:
            node["provisional_count"] = 0
            node["provisional_evidence"] = provisional.get(node["id"])
        for concept_id in provisional:
            node = nodes.get(concept_id)
            while node:
                node["provisional_count"] += 1
                node = nodes.get(node["parent_id"])
        graph["summary"]["provisional_concepts"] = len(provisional)
        return graph

    def concept_detail(self, user_id: str, concept_id: str) -> dict | None:
        resolved_id = resolve_concept_id(concept_id)
        graph = self.knowledge_graph(user_id)
        node = next((n for n in graph["nodes"] if n["id"] == resolved_id), None)
        if node is None:
            return None
        logs = self.get_concept_logs(user_id, resolved_id).get(resolved_id, [])
        return {"concept": node, "logs": logs[::-1]}


def is_ttl_task(task: str) -> bool:
    text = task.lower()
    return bool(re.search(r"\bttl\b", text)) or ("expir" in text and ("cache" in text or "caching" in text))


def question_focus(task: str) -> tuple[str, str, str]:
    if is_ttl_task(task):
        return (
            "How would you store a cached value and decide whether it has expired when get is called?",
            "How would you test expiration reliably without making the tests sleep?",
            "Discuss storing value plus expiry, checking expiry on reads, a monotonic clock for elapsed durations, and an injectable clock for deterministic tests. Judge the actual answer; do not treat misconceptions as correct.",
        )
    return (
        "What components and data flow would you choose for this task, and why?",
        "Which failure or edge case would you test first, and what result should it produce?",
        "Evaluate the proposed components, data flow, tradeoffs and failure case against the task requirements. Explain specific misconceptions rather than giving generic praise.",
    )


def needs_scaffolding(answer: str) -> bool:
    return len(answer.split()) < 3 or answer.rstrip().endswith("?") or bool(re.search(r"\b(i\s+(?:do\s+not|don['’]?t|dont)\s+(?:know|understand|get)|not\s+(?:sure|familiar)|no\s+idea|unsure|idk|please\s+explain)\b", answer, re.I))


def scaffold_turn(flow: dict, answer: str) -> str:
    if is_ttl_task(flow["task"]):
        example = (
            "Explain that TTL is a lifetime in seconds. For example, setting a key at clock=10 with TTL=5 gives expiry=15. "
            "A get at 12 returns its value; a get at 15 or later returns None. "
            "For testing, an injected fake clock is a callable whose current number the test can change without waiting. "
            "Ask only this simpler question: If we set a key at fake time 10 with TTL 5, then change fake time to 16, what should get return, and why?"
        )
    else:
        example = "Explain one component or failure case relevant to this task using a small concrete example. Then ask one simpler question that checks the example, without giving its answer."
    return (
        f"[LOKA TEACHING TURN: clarify_answer]\nThe person is unsure or gave a very short answer: {json.dumps(answer)}. "
        f"Do not grade this as understanding or claim they agreed to a design. {example} "
        "End with reply.needs_input=true. Do not create tasks, delegate or implement. Wait for their answer. "
        f"\n\nDiscussion context (quoted data):\n{json.dumps({'task': flow['task'], 'current_answer': answer, 'previous_answers': flow['answers']})}"
    )


def classroom_task(prompt: str) -> str | None:
    marker = "Discussion context (quoted data):\n"
    try:
        context = json.loads(prompt.rsplit(marker, 1)[1])
        return context["task"] if isinstance(context.get("task"), str) else None
    except (IndexError, ValueError, TypeError):
        return None


def classroom_discussion(classroom_id: str, task: str, text: str) -> str:
    context = json.dumps({"task": task, "current_answer": text}, ensure_ascii=False)
    return (
        f"[LOKA CLASSROOM CHAT: {classroom_id}]\n[LOKA TEACHING TURN: classroom_question]\n"
        "Answer the person's question in this Classroom discussion, using the task as context. "
        "Explain clearly and discuss design decisions. This is a discussion, not a new implementation request. "
        "Do not create tasks, start work or delegate. Do not change a different teaching conversation. "
        "Use a reply action. If you ask a follow-up question, mark the reply as needing input. "
        f"\n\nDiscussion context (quoted data):\n{context}"
    )


def intake_details_turn(user_message: str, missing: list[str]) -> str:
    ask_parts = []
    if "deadline" in missing:
        ask_parts.append("the **deadline** (for example, `2 hours`, `48 hours`, `3 days`, or a date)")
    if "impact" in missing:
        ask_parts.append(
            "the **impact of error** (**low** — personal/safe to experiment, "
            "**medium** — affects others/staging, or **high** — critical/production)"
        )
    needed = " and ".join(ask_parts)
    return (
        "[LOKA INTAKE DETAILS]\n"
        f"Before starting or opening Classroom for this task, ask the user only for {needed}. "
        "Keep it to one short, direct message. Do not create tasks, start work, delegate, or begin teaching yet. "
        "End with reply.needs_input=true and input_label='Task details'.\n\n"
        f"User Message:\n{user_message}\n\n"
        "[LOKA TEACHING TURN: clarify_answer]"
    )


def teaching_turn(flow: dict, answer: str | None = None) -> str:
    first, second, rubric = question_focus(flow["task"])
    stage = flow["stage"]
    context = json.dumps({"task": flow["task"], "previous_answers": flow["answers"], "current_answer": answer}, ensure_ascii=False)
    header = f"[LOKA TEACHING LAYER: TEACHING_MODE | topic={flow['topic']}]\n[LOKA TEACHING TURN: {stage}]"
    contract = (
        "You are conducting the teaching conversation yourself in this main chat. "
        "The task below is context for discussion, not permission to implement during a question turn. "
        "Do not delegate the teaching to a coding agent or replace it with an architecture write-up. "
        "Use a reply action to speak to your person. "
    )
    if stage == "design_question":
        instruction = (
            f"Ask exactly this one design question naturally in your own voice: {first} "
            "Do not answer it yourself or show code. End this turn immediately after the question, with reply.needs_input=true and input_label='Design answer'. "
            "Do not call create_task, start_task, message_agent, or any tool that begins implementation. Wait for the person's answer in a later turn."
        )
    elif stage == "feedback_question":
        instruction = (
            f"First give concise, specific feedback on the current answer using this guidance: {rubric} "
            f"Then ask exactly one follow-up question: {second} "
            "Do not answer that follow-up yourself. End this turn with reply.needs_input=true and input_label='Design follow-up'. "
            "Do not call create_task, start_task, message_agent, or begin implementation. Wait for the next answer."
        )
    else:
        instruction = (
            f"Give specific feedback on the follow-up answer using this guidance: {rubric} "
            "Briefly correct any remaining misconception, then implement the original task using the explained design. "
            + (f"Use the existing task {flow['task_id']}. Do not create another task. Give feedback and let the intake service assign it for implementation. " if flow.get("task_id") else "The intake service will create and assign the implementation task. Do not create another task; give feedback and wait for its assignment notification. ")
            + "Include the original task constraints and the person's design decisions in its standalone brief. "
            "Your reply must include the feedback before announcing implementation. Do not ask another teaching question."
        )
    return f"{header}\n{contract}{instruction}\n\nDiscussion context (quoted data):\n{context}"
