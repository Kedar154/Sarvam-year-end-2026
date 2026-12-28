"""SQLite persistence layer for Kalo (WAL mode, one connection per operation)."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from engine.skills import Evidence, assess

BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS skills (
    user_id TEXT,
    skill TEXT,
    keep INTEGER DEFAULT 1,
    PRIMARY KEY (user_id, skill)
);

CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY,
    user_id TEXT,
    skill TEXT,
    kind TEXT,
    result REAL,
    hints INTEGER DEFAULT 0,
    task_id TEXT,
    note TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    user_id TEXT,
    text TEXT,
    state TEXT,
    skill TEXT,
    tag_probability REAL,
    hours_left REAL,
    high_risk INTEGER,
    risk_reason TEXT,
    mode TEXT,
    rule TEXT,
    reason TEXT,
    suggested_mode TEXT,
    hints_used INTEGER DEFAULT 0,
    dialogue TEXT,
    brief TEXT,
    runner TEXT,
    runner_ref TEXT,
    result TEXT,
    error TEXT,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY,
    task_id TEXT,
    inputs TEXT,
    outcome TEXT,
    rule TEXT,
    overridden_to TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY,
    product TEXT,
    model TEXT,
    ms INTEGER,
    ok INTEGER,
    detail TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS profiles (
    user_id TEXT PRIMARY KEY,
    profile TEXT,
    language TEXT DEFAULT 'en-IN',
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS rate_limits (
    id INTEGER PRIMARY KEY,
    user_id TEXT,
    bucket TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS concept_nodes (
    user_id TEXT NOT NULL,
    concept_id TEXT NOT NULL,
    name TEXT NOT NULL,
    parent_id TEXT,
    description TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, concept_id)
);

CREATE TABLE IF NOT EXISTS concept_logs (
    id INTEGER PRIMARY KEY,
    user_id TEXT NOT NULL,
    concept_id TEXT NOT NULL,
    task_id TEXT,
    task_title TEXT DEFAULT '',
    decision_id TEXT DEFAULT '',
    mode TEXT DEFAULT 'lead',
    attempt INTEGER DEFAULT 1,
    accepted INTEGER DEFAULT 0,
    assistance_level TEXT DEFAULT 'none',
    attribution TEXT NOT NULL,
    pending_retry INTEGER DEFAULT 0,
    question TEXT DEFAULT '',
    user_answer TEXT DEFAULT '',
    objective TEXT DEFAULT '',
    feedback TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_evidence_user_skill ON evidence (user_id, skill, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_user_created ON tasks (user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_decisions_task ON decisions (task_id);
CREATE INDEX IF NOT EXISTS idx_rate_limits_lookup ON rate_limits (bucket, user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_concept_logs_lookup ON concept_logs (user_id, concept_id, created_at);
"""

EXTRA_TASK_COLUMNS: dict[str, str] = {
    "top_skills": "TEXT DEFAULT '[]'",
    "needs_self_rating": "INTEGER DEFAULT 0",
    "user_lowered_risk": "INTEGER DEFAULT 0",
    "skipped_question": "INTEGER DEFAULT 0",
    "answered_question": "INTEGER DEFAULT 0",
    "just_do_it": "INTEGER DEFAULT 0",
    "prompt": "TEXT",
    "runner_status": "TEXT",
    "runner_url": "TEXT",
    "skill_before": "TEXT",
    "skill_after": "TEXT",
    "notice": "TEXT",
    "design_text": "TEXT DEFAULT ''",
    "checklist": "TEXT",
    "approval_status": "TEXT",
    "boot_id": "TEXT",
    "deadline_set_at": "TEXT",
    "risk_unknown": "INTEGER DEFAULT 0",
    "lesson": "TEXT",
}

# States where the deadline is still counting down.
COUNTDOWN_STATES = {"new", "needs_skill", "needs_level", "decided", "collecting", "ready", "failed"}

SAMPLE_NOTE = "sample_profile"

JSON_TASK_FIELDS = {
    "top_skills",
    "dialogue",
    "prompt",
    "result",
    "skill_before",
    "skill_after",
    "checklist",
    "lesson",
}

BOOL_TASK_FIELDS = {
    "high_risk",
    "needs_self_rating",
    "user_lowered_risk",
    "skipped_question",
    "answered_question",
    "just_do_it",
    "risk_unknown",
}

UPDATABLE_TASK_COLUMNS = {
    "text",
    "state",
    "skill",
    "tag_probability",
    "hours_left",
    "high_risk",
    "risk_reason",
    "mode",
    "rule",
    "reason",
    "suggested_mode",
    "hints_used",
    "dialogue",
    "brief",
    "runner",
    "runner_ref",
    "result",
    "error",
    "updated_at",
    *EXTRA_TASK_COLUMNS.keys(),
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_utc(dt: datetime | None = None) -> str:
    value = dt if dt is not None else utc_now()
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc(value: str | None) -> datetime:
    if not value:
        return utc_now()
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def utc_day_start_iso(dt: datetime | None = None) -> str:
    value = (dt or utc_now()).astimezone(timezone.utc)
    return value.strftime("%Y-%m-%dT00:00:00Z")


def backdated_iso(age_days: float, now: datetime | None = None) -> str:
    base = now or utc_now()
    return format_utc(base - timedelta(days=age_days))


def remaining_hours(
    hours_left: float | None,
    set_at: str | None,
    *,
    now: datetime | None = None,
) -> float | None:
    """Hours left now, given the hours that were left when the deadline was set."""
    if hours_left is None or not set_at:
        return hours_left
    elapsed = ((now or utc_now()) - parse_utc(set_at)).total_seconds()
    if elapsed < 60:
        return hours_left
    return max(0.0, round(float(hours_left) - elapsed / 3600.0, 2))


def _serialize_field(key: str, value: Any) -> Any:
    if key in JSON_TASK_FIELDS:
        if value is None:
            return None
        return json.dumps(value)
    if key in BOOL_TASK_FIELDS:
        return 1 if bool(value) else 0
    return value


def _deserialize_task(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    for key in JSON_TASK_FIELDS:
        raw = data.get(key)
        if raw is None or raw == "":
            data[key] = [] if key in {"top_skills", "dialogue"} else None
        elif isinstance(raw, str):
            try:
                data[key] = json.loads(raw)
            except ValueError:
                data[key] = [] if key in {"top_skills", "dialogue"} else None
    for key in BOOL_TASK_FIELDS:
        data[key] = bool(data.get(key, 0))
    if data.get("hints_used") is None:
        data["hints_used"] = 0
    if data.get("design_text") is None:
        data["design_text"] = ""
    if data.get("state") in COUNTDOWN_STATES:
        data["hours_left"] = remaining_hours(
            data.get("hours_left"),
            data.get("deadline_set_at") or data.get("created_at"),
        )
    return data


class Store:
    """Thread-safe SQLite store creating a fresh WAL-mode connection per operation."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._mem_uri: str | None = None
        self._mem_anchor: sqlite3.Connection | None = None
        if self.db_path == ":memory:":
            self._mem_uri = f"file:kalo_mem_{uuid.uuid4().hex}?mode=memory&cache=shared"
            self._mem_anchor = sqlite3.connect(self._mem_uri, uri=True, timeout=10.0, check_same_thread=False)
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        if self._mem_uri is not None:
            conn = sqlite3.connect(self._mem_uri, uri=True, timeout=10.0, check_same_thread=False)
        else:
            conn = sqlite3.connect(self.db_path, timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def init_db(self) -> None:
        path = Path(self.db_path)
        if self.db_path != ":memory:" and path.parent and str(path.parent) not in {".", ""}:
            path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            if self._mem_uri is None:
                conn.execute("PRAGMA journal_mode=WAL;")  # stored in the file, so once is enough
            conn.executescript(BASE_SCHEMA)
            existing = {
                row["name"] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()
            }
            for col_name, col_def in EXTRA_TASK_COLUMNS.items():
                if col_name not in existing:
                    conn.execute(f"ALTER TABLE tasks ADD COLUMN {col_name} {col_def}")
            profile_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(profiles)").fetchall()
            }
            if "language" not in profile_cols:
                conn.execute("ALTER TABLE profiles ADD COLUMN language TEXT DEFAULT 'en-IN'")
            concept_log_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(concept_logs)").fetchall()
            }
            if "assistance_level" not in concept_log_cols:
                conn.execute("ALTER TABLE concept_logs ADD COLUMN assistance_level TEXT DEFAULT 'none'")
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------
    def create_task(self, task: dict[str, Any]) -> dict[str, Any]:
        now_iso = format_utc()
        row = dict(task)
        row.setdefault("created_at", now_iso)
        row.setdefault("updated_at", now_iso)
        row.setdefault("hints_used", 0)
        row.setdefault("dialogue", [])
        row.setdefault("top_skills", [])
        row.setdefault("needs_self_rating", False)
        row.setdefault("user_lowered_risk", False)
        row.setdefault("skipped_question", False)
        row.setdefault("answered_question", False)
        row.setdefault("just_do_it", False)
        row.setdefault("design_text", "")
        row.setdefault("risk_unknown", False)
        row.setdefault("deadline_set_at", row["created_at"])

        columns = [
            "id", "user_id", "text", "state", "skill", "tag_probability",
            "hours_left", "high_risk", "risk_reason", "mode", "rule", "reason",
            "suggested_mode", "hints_used", "dialogue", "brief", "runner",
            "runner_ref", "result", "error", "created_at", "updated_at",
            *EXTRA_TASK_COLUMNS.keys(),
        ]
        values = [_serialize_field(col, row.get(col)) for col in columns]
        placeholders = ", ".join("?" for _ in columns)
        col_sql = ", ".join(columns)

        conn = self._connect()
        try:
            conn.execute(f"INSERT INTO tasks ({col_sql}) VALUES ({placeholders})", values)
            conn.commit()
            saved = conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                (row["id"], row["user_id"]),
            ).fetchone()
            return _deserialize_task(saved)
        finally:
            conn.close()

    def get_task(self, user_id: str, task_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                (task_id, user_id),
            ).fetchone()
            return _deserialize_task(row) if row is not None else None
        finally:
            conn.close()

    def update_task(
        self,
        user_id: str,
        task_id: str,
        fields: dict[str, Any],
        *,
        expected_state: str | None = None,
    ) -> dict[str, Any] | None:
        """Update a task. With expected_state, change nothing (and return None) if it has moved on."""
        updates = {k: v for k, v in fields.items() if k in UPDATABLE_TASK_COLUMNS}
        updates["updated_at"] = format_utc()
        if "hours_left" in updates:
            updates["deadline_set_at"] = updates["updated_at"]
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        params = [_serialize_field(col, val) for col, val in updates.items()]
        params.extend([task_id, user_id])
        state_clause = ""
        if expected_state is not None:
            state_clause = " AND state = ?"
            params.append(expected_state)

        conn = self._connect()
        try:
            cur = conn.execute(
                f"UPDATE tasks SET {set_clause} WHERE id = ? AND user_id = ?{state_clause}",
                params,
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                (task_id, user_id),
            ).fetchone()
            return _deserialize_task(row) if row is not None else None
        finally:
            conn.close()

    def claim_task_for_run(self, user_id: str, task_id: str, *, allowed_states: tuple[str, ...] = ("decided", "ready", "failed")) -> bool:
        """Atomically transition a task into 'running'. Returns False if already running/done or missing."""
        placeholders = ", ".join("?" for _ in allowed_states)
        now_iso = format_utc()
        conn = self._connect()
        try:
            cur = conn.execute(
                f"UPDATE tasks SET state = 'running', error = NULL, runner_ref = NULL, runner_status = NULL, updated_at = ? "
                f"WHERE id = ? AND user_id = ? AND state IN ({placeholders})",
                [now_iso, task_id, user_id, *allowed_states],
            )
            conn.commit()
            return cur.rowcount == 1
        finally:
            conn.close()

    def list_tasks(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM tasks WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [_deserialize_task(row) for row in rows]
        finally:
            conn.close()

    def count_tasks_today_for_user(self, user_id: str) -> int:
        start = utc_day_start_iso()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM tasks WHERE user_id = ? AND created_at >= ?",
                (user_id, start),
            ).fetchone()
            return int(row["cnt"]) if row else 0
        finally:
            conn.close()

    def count_tasks_today_total(self) -> int:
        start = utc_day_start_iso()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM tasks WHERE created_at >= ?",
                (start,),
            ).fetchone()
            return int(row["cnt"]) if row else 0
        finally:
            conn.close()

    def fail_orphaned_demo_tasks(self, current_boot_id: str) -> int:
        """Mark any in-flight demo tasks from a previous server boot as failed (retryable)."""
        now_iso = format_utc()
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE tasks SET state = 'failed', error = ?, boot_id = NULL, updated_at = ? "
                "WHERE state = 'running' AND COALESCE(runner, 'demo') = 'demo' "
                "AND boot_id IS NOT NULL AND boot_id != ?",
                (
                    "Server restarted while generating. Click Retry to run again.",
                    now_iso,
                    current_boot_id,
                ),
            )
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def complete_demo_run(
        self,
        user_id: str,
        task_id: str,
        runner_ref: str,
        fields: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Atomically complete a background demo run if it is still the active run."""
        updates = {k: v for k, v in fields.items() if k in UPDATABLE_TASK_COLUMNS}
        updates["updated_at"] = format_utc()
        set_clause = ", ".join(f"{col} = ?" for col in updates)
        params = [_serialize_field(col, val) for col, val in updates.items()]
        params.extend([task_id, user_id, runner_ref])

        conn = self._connect()
        try:
            cur = conn.execute(
                f"UPDATE tasks SET {set_clause} "
                "WHERE id = ? AND user_id = ? AND state = 'running' AND runner_ref = ?",
                params,
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                (task_id, user_id),
            ).fetchone()
            return _deserialize_task(row) if row is not None else None
        finally:
            conn.close()

    def fail_unconfirmed_mcp_tasks(
        self,
        max_age_seconds: int = 180,
        *,
        task_id: str | None = None,
    ) -> int:
        """Release MCP tasks that never received a quest id, e.g. after a restart mid-start."""
        now = utc_now()
        params: list[Any] = [
            "The agent never confirmed this task. Check your agent for it, then click Retry.",
            format_utc(now),
            format_utc(now - timedelta(seconds=max_age_seconds)),
        ]
        task_clause = ""
        if task_id is not None:
            task_clause = " AND id = ?"
            params.append(task_id)
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE tasks SET state = 'failed', error = ?, updated_at = ? "
                "WHERE state = 'running' AND runner = 'mcp' AND runner_ref IS NULL AND updated_at < ?"
                + task_clause,
                params,
            )
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def fail_stale_running_demo_tasks(self, max_age_seconds: int = 180) -> int:
        """Mark any demo task stuck in 'running' past max_age_seconds as failed."""
        now = utc_now()
        cutoff_iso = format_utc(now - timedelta(seconds=max_age_seconds))
        now_iso = format_utc(now)
        conn = self._connect()
        try:
            cur = conn.execute(
                "UPDATE tasks SET state = 'failed', error = ?, updated_at = ? "
                "WHERE state = 'running' AND COALESCE(runner, 'demo') = 'demo' AND updated_at < ?",
                ("Task timed out after 3 minutes while running. Click Retry to run again.", now_iso, cutoff_iso),
            )
            conn.commit()
            return cur.rowcount
        finally:
            conn.close()

    def fail_task_if_stale_running(
        self,
        user_id: str,
        task_id: str,
        max_age_seconds: int = 180,
        current_boot_id: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now()
        cutoff_iso = format_utc(now - timedelta(seconds=max_age_seconds))
        now_iso = format_utc(now)
        conn = self._connect()
        try:
            if current_boot_id:
                conn.execute(
                    "UPDATE tasks SET state = 'failed', error = ?, boot_id = NULL, updated_at = ? "
                    "WHERE id = ? AND user_id = ? AND state = 'running' "
                    "AND COALESCE(runner, 'demo') = 'demo' "
                    "AND boot_id IS NOT NULL AND boot_id != ?",
                    (
                        "Server restarted while generating. Click Retry to run again.",
                        now_iso,
                        task_id,
                        user_id,
                        current_boot_id,
                    ),
                )
            conn.execute(
                "UPDATE tasks SET state = 'failed', error = ?, updated_at = ? "
                "WHERE id = ? AND user_id = ? AND state = 'running' "
                "AND COALESCE(runner, 'demo') = 'demo' AND updated_at < ?",
                (
                    "Task timed out after 3 minutes while running. Click Retry to run again.",
                    now_iso,
                    task_id,
                    user_id,
                    cutoff_iso,
                ),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                (task_id, user_id),
            ).fetchone()
            return _deserialize_task(row) if row is not None else None
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Skills & Evidence
    # ------------------------------------------------------------------
    def get_skill_keep(self, user_id: str, skill: str) -> bool:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT keep FROM skills WHERE user_id = ? AND skill = ?",
                (user_id, skill),
            ).fetchone()
            if row is None:
                return True
            return bool(row["keep"])
        finally:
            conn.close()

    def get_all_skill_keeps(self, user_id: str) -> dict[str, bool]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT skill, keep FROM skills WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            return {row["skill"]: bool(row["keep"]) for row in rows}
        finally:
            conn.close()

    def set_skill_keep(self, user_id: str, skill: str, keep: bool) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO skills (user_id, skill, keep) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id, skill) DO UPDATE SET keep = excluded.keep",
                (user_id, skill, 1 if keep else 0),
            )
            conn.commit()
        finally:
            conn.close()

    def add_evidence(
        self,
        user_id: str,
        skill: str,
        kind: str,
        result: float,
        *,
        hints: int = 0,
        task_id: str | None = None,
        note: str | None = None,
        created_at: str | None = None,
    ) -> int:
        ts = created_at or format_utc()
        conn = self._connect()
        try:
            cur = conn.execute(
                "INSERT INTO evidence (user_id, skill, kind, result, hints, task_id, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, skill, kind, float(result), int(hints), task_id, note, ts),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def replace_past_work_evidence(
        self,
        user_id: str,
        skill: str,
        result: float,
        note: str = "past_work_estimate",
    ) -> int:
        ts = format_utc()
        conn = self._connect()
        try:
            conn.execute(
                "DELETE FROM evidence WHERE user_id = ? AND skill = ? AND kind = 'past_work'",
                (user_id, skill),
            )
            cur = conn.execute(
                "INSERT INTO evidence (user_id, skill, kind, result, hints, task_id, note, created_at) "
                "VALUES (?, ?, 'past_work', ?, 0, NULL, ?, ?)",
                (user_id, skill, float(result), note, ts),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def has_self_rating(self, user_id: str, skill: str) -> bool:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT 1 FROM evidence WHERE user_id = ? AND skill = ? AND kind = 'self_rating' LIMIT 1",
                (user_id, skill),
            ).fetchone()
            return row is not None
        finally:
            conn.close()

    def get_evidence_for_skill(self, user_id: str, skill: str, *, now: datetime | None = None) -> list[Evidence]:
        ref_now = now or utc_now()
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT kind, result, hints, task_id, note, created_at FROM evidence "
                "WHERE user_id = ? AND skill = ? ORDER BY created_at ASC, id ASC",
                (user_id, skill),
            ).fetchall()
        finally:
            conn.close()

        items: list[Evidence] = []
        for row in rows:
            age_days = max(0.0, (ref_now - parse_utc(row["created_at"])).total_seconds() / 86400.0)
            items.append(
                Evidence(
                    kind=row["kind"],
                    result=float(row["result"]),
                    age_days=age_days,
                    hints=int(row["hints"] or 0),
                    task_id=row["task_id"],
                    practice=row["note"] != "level_check",
                )
            )
        return items

    def assess_skill(self, user_id: str, skill: str, *, now: datetime | None = None) -> dict[str, Any]:
        ev = self.get_evidence_for_skill(user_id, skill, now=now)
        metrics = assess(ev)
        if metrics["days_since"] is not None:
            metrics["days_since"] = round(float(metrics["days_since"]), 1)
        metrics["has_evidence"] = any(e.kind != "ai_wrote" for e in ev)
        return metrics

    def list_tasks(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT id, text, state, mode, skill, created_at, updated_at FROM tasks "
                "WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def prune_old_logs(self, *, rate_limit_days: int = 2, usage_days: int = 30) -> None:
        """Forget old limit counters (including hashed network addresses) and old usage rows."""
        conn = self._connect()
        try:
            conn.execute(
                "DELETE FROM rate_limits WHERE created_at < ?",
                (format_utc(utc_now() - timedelta(days=rate_limit_days)),),
            )
            conn.execute(
                "DELETE FROM usage WHERE created_at < ?",
                (format_utc(utc_now() - timedelta(days=usage_days)),),
            )
            conn.commit()
        finally:
            conn.close()

    def has_real_evidence(self, user_id: str) -> bool:
        """True when the user has skill history of their own, not only sample profile data."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT 1 FROM evidence WHERE user_id = ? AND COALESCE(note, '') != ? LIMIT 1",
                (user_id, SAMPLE_NOTE),
            ).fetchone()
            return row is not None
        finally:
            conn.close()

    def reserve_rate_limit(
        self,
        bucket: str,
        limits: list[tuple[str, int]],
        total_limit: int,
    ) -> str | None:
        """Atomically check and use one slot. Returns None if allowed, else 'total' or the blocked id."""
        start = utc_day_start_iso()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            for owner, limit in limits:
                used = conn.execute(
                    "SELECT COUNT(*) FROM rate_limits WHERE user_id = ? AND bucket = ? AND created_at >= ?",
                    (owner, bucket, start),
                ).fetchone()[0]
                if used >= limit:
                    conn.rollback()
                    return owner
            total = conn.execute(
                "SELECT COUNT(*) FROM rate_limits WHERE bucket = ? AND created_at >= ? AND user_id NOT LIKE 'ip:%'",
                (bucket, start),
            ).fetchone()[0]
            if total >= total_limit:
                conn.rollback()
                return "total"
            now_iso = format_utc()
            conn.executemany(
                "INSERT INTO rate_limits (user_id, bucket, created_at) VALUES (?, ?, ?)",
                [(owner, bucket, now_iso) for owner, _limit in limits],
            )
            conn.commit()
            return None
        finally:
            conn.close()

    def record_rate_limit(self, user_id: str, bucket: str) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO rate_limits (user_id, bucket, created_at) VALUES (?, ?, ?)",
                (user_id, bucket, format_utc()),
            )
            conn.commit()
        finally:
            conn.close()

    def count_rate_limit_today(self, user_id: str, bucket: str) -> int:
        start = utc_day_start_iso()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM rate_limits WHERE user_id = ? AND bucket = ? AND created_at >= ?",
                (user_id, bucket, start),
            ).fetchone()
            return int(row["cnt"]) if row else 0
        finally:
            conn.close()

    def count_rate_limit_today_total(self, bucket: str) -> int:
        start = utc_day_start_iso()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM rate_limits WHERE bucket = ? AND created_at >= ?",
                (bucket, start),
            ).fetchone()
            return int(row["cnt"]) if row else 0
        finally:
            conn.close()

    def get_evidence_rows(self, user_id: str, skill: str | None = None) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            if skill is not None:
                rows = conn.execute(
                    "SELECT * FROM evidence WHERE user_id = ? AND skill = ? ORDER BY created_at ASC, id ASC",
                    (user_id, skill),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM evidence WHERE user_id = ? ORDER BY created_at ASC, id ASC",
                    (user_id,),
                ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    def replace_user_profile_data(
        self,
        user_id: str,
        profile_name: str,
        evidence_seed: list[dict[str, Any]],
    ) -> None:
        now = utc_now()
        now_iso = format_utc(now)
        conn = self._connect()
        try:
            conn.execute("DELETE FROM evidence WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM skills WHERE user_id = ?", (user_id,))
            for item in evidence_seed:
                age_days = float(item.get("age_days", 0.0))
                created_at = item.get("created_at") or backdated_iso(age_days, now=now)
                conn.execute(
                    "INSERT INTO evidence (user_id, skill, kind, result, hints, task_id, note, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        user_id,
                        item["skill"],
                        item["kind"],
                        float(item["result"]),
                        int(item.get("hints", 0)),
                        item.get("task_id"),
                        item.get("note", SAMPLE_NOTE),
                        created_at,
                    ),
                )
            conn.execute(
                "INSERT INTO profiles (user_id, profile, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET profile = excluded.profile, updated_at = excluded.updated_at",
                (user_id, profile_name, now_iso),
            )
            conn.commit()
        finally:
            conn.close()

    def get_profile(self, user_id: str) -> str:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT profile FROM profiles WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            return str(row["profile"]) if row and row["profile"] else "default"
        finally:
            conn.close()

    def get_user_language(self, user_id: str) -> str:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT language FROM profiles WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            val = str(row["language"]).strip() if row and row["language"] else "en-IN"
            return val or "en-IN"
        finally:
            conn.close()

    def set_user_language(self, user_id: str, language: str) -> str:
        now_iso = format_utc()
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO profiles (user_id, profile, language, updated_at) VALUES (?, 'default', ?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET language = excluded.language, updated_at = excluded.updated_at",
                (user_id, language, now_iso),
            )
            conn.commit()
            return language
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Decisions (joined via tasks for user_id isolation)
    # ------------------------------------------------------------------
    def log_decision(
        self,
        task_id: str,
        inputs: dict[str, Any],
        outcome: str,
        rule: str,
        *,
        overridden_to: str | None = None,
    ) -> int:
        conn = self._connect()
        try:
            cur = conn.execute(
                "INSERT INTO decisions (task_id, inputs, outcome, rule, overridden_to, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (task_id, json.dumps(inputs), outcome, rule, overridden_to, format_utc()),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def get_decisions_for_task(self, user_id: str, task_id: str) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT d.id, d.task_id, d.inputs, d.outcome, d.rule, d.overridden_to, d.created_at "
                "FROM decisions d "
                "JOIN tasks t ON t.id = d.task_id "
                "WHERE t.user_id = ? AND d.task_id = ? "
                "ORDER BY d.id ASC",
                (user_id, task_id),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                item = dict(row)
                try:
                    item["inputs"] = json.loads(item["inputs"]) if item["inputs"] else {}
                except ValueError:
                    item["inputs"] = {}
                out.append(item)
            return out
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Usage logging (metadata only, never prompts/content/secrets)
    # ------------------------------------------------------------------
    def log_usage(self, product: str, model: str, ms: int, ok: bool, detail: str = "") -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO usage (product, model, ms, ok, detail, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (str(product), str(model), int(ms), 1 if ok else 0, str(detail)[:200], format_utc()),
            )
            conn.commit()
        finally:
            conn.close()

    def get_usage_rows(self, limit: int = 100) -> list[dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM usage ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # Skill Knowledge Graph: per-concept nodes & interaction logs
    # ------------------------------------------------------------------
    def register_concept_node(
        self,
        user_id: str,
        concept_id: str,
        name: str,
        *,
        parent_id: str | None = None,
        description: str = "",
    ) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "INSERT INTO concept_nodes (user_id, concept_id, name, parent_id, description, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(user_id, concept_id) DO UPDATE SET "
                "name = COALESCE(NULLIF(excluded.name, ''), concept_nodes.name), "
                "parent_id = COALESCE(excluded.parent_id, concept_nodes.parent_id)",
                (user_id, concept_id, name, parent_id, description[:400], format_utc()),
            )
            conn.commit()
        finally:
            conn.close()

    def get_custom_concepts(self, user_id: str) -> dict[str, dict[str, Any]]:
        conn = self._connect()
        try:
            rows = conn.execute(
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
        finally:
            conn.close()

    def add_concept_log(
        self,
        user_id: str,
        concept_id: str,
        *,
        attribution: str,
        accepted: bool,
        assistance_level: str = "none",
        mode: str = "lead",
        attempt: int = 1,
        pending_retry: bool = False,
        task_id: str | None = None,
        task_title: str = "",
        decision_id: str = "",
        question: str = "",
        user_answer: str = "",
        objective: str = "",
        feedback: str = "",
        created_at: str | None = None,
    ) -> int:
        ts = created_at or format_utc()
        conn = self._connect()
        try:
            cur = conn.execute(
                "INSERT INTO concept_logs ("
                "user_id, concept_id, task_id, task_title, decision_id, mode, attempt, accepted, "
                "assistance_level, attribution, pending_retry, question, user_answer, objective, feedback, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    user_id,
                    concept_id,
                    task_id,
                    str(task_title or "")[:200],
                    str(decision_id or "")[:100],
                    str(mode or "lead")[:32],
                    max(0, int(attempt)),
                    1 if accepted else 0,
                    str(assistance_level or "none")[:32],
                    str(attribution),
                    1 if pending_retry else 0,
                    str(question or "")[:600],
                    str(user_answer or "")[:1000],
                    str(objective or "")[:400],
                    str(feedback or "")[:800],
                    ts,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)
        finally:
            conn.close()

    def get_concept_logs(
        self,
        user_id: str,
        concept_id: str | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        conn = self._connect()
        try:
            if concept_id is not None:
                rows = conn.execute(
                    "SELECT * FROM concept_logs WHERE user_id = ? AND concept_id = ? "
                    "ORDER BY created_at ASC, id ASC",
                    (user_id, concept_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM concept_logs WHERE user_id = ? ORDER BY created_at ASC, id ASC",
                    (user_id,),
                ).fetchall()
        finally:
            conn.close()

        grouped: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            item = dict(row)
            item["accepted"] = bool(item.get("accepted"))
            item["pending_retry"] = bool(item.get("pending_retry"))
            cid = str(item["concept_id"])
            grouped.setdefault(cid, []).append(item)
        return grouped

    def replace_concept_profile_seeds(
        self,
        user_id: str,
        seed_logs: list[dict[str, Any]],
    ) -> None:
        now = utc_now()
        conn = self._connect()
        try:
            conn.execute("DELETE FROM concept_logs WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM concept_nodes WHERE user_id = ?", (user_id,))
            for item in seed_logs:
                age_days = float(item.get("age_days", 0))
                created_at = format_utc(now - timedelta(days=age_days))
                default_level = (
                    "none"
                    if item["attribution"] == "solo"
                    else ("hint" if item["attribution"] == "assisted" else ("explanation" if item["attribution"] == "exposure" else "ai_resolved"))
                )
                conn.execute(
                    "INSERT INTO concept_logs ("
                    "user_id, concept_id, task_id, task_title, decision_id, mode, attempt, accepted, "
                    "assistance_level, attribution, pending_retry, question, user_answer, objective, feedback, created_at"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)",
                    (
                        user_id,
                        str(item["concept_id"]),
                        item.get("task_id"),
                        str(item.get("task_title") or "Sample profile history"),
                        str(item.get("decision_id") or "sample"),
                        str(item.get("mode") or "lead"),
                        int(item.get("attempt") or 1),
                        1 if item.get("accepted", True) else 0,
                        str(item.get("assistance_level") or default_level),
                        str(item["attribution"]),
                        str(item.get("question") or ""),
                        str(item.get("user_answer") or ""),
                        str(item.get("objective") or ""),
                        str(item.get("feedback") or ""),
                        created_at,
                    ),
                )
            conn.commit()
        finally:
            conn.close()
