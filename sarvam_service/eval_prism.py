"""
Mini Prism eval inspired by Mokshitsharma/molbhav/evals/prism-test.ts.
Compares our deterministic heuristic vs live Sarvam Prism across 9 developer scenarios.
"""

from __future__ import annotations

import asyncio
import sys

from config import get_settings
from sarvam_client import SarvamClient
from teaching_engine import deterministic_fallback_mode

SCENARIOS = [
    ("Urgent prod hotfix, low skill", "direct_helping", {"task_description": "Fix checkout 500 error in prod", "topic": "payments", "skill_level": 25, "skill_confidence": 0.3, "familiarity": "low", "times_worked_on": 1, "risk_score": 0.95, "task_type": "production", "deadline_hours": 1.0}),
    ("High skill, relaxed deadline", "direct_helping", {"task_description": "Add healthcheck endpoint", "topic": "fastapi", "skill_level": 88, "skill_confidence": 0.85, "familiarity": "high", "times_worked_on": 20, "risk_score": 0.2, "task_type": "personal", "deadline_hours": 48.0}),
    ("Tight deadline personal project", "direct_helping", {"task_description": "Finish hackathon demo script before submission", "topic": "async_python", "skill_level": 40, "skill_confidence": 0.4, "familiarity": "medium", "times_worked_on": 3, "risk_score": 0.5, "task_type": "personal", "deadline_hours": 2.5}),
    ("Far deadline, low skill, personal", "teaching_mode", {"task_description": "Build rate limiter middleware", "topic": "rate_limiting", "skill_level": 20, "skill_confidence": 0.25, "familiarity": "low", "times_worked_on": 0, "risk_score": 0.25, "task_type": "personal", "deadline_hours": 72.0}),
    ("Far deadline, beginner DB indexing", "teaching_mode", {"task_description": "Design composite indexes for analytics queries", "topic": "postgres_indexing", "skill_level": 28, "skill_confidence": 0.3, "familiarity": "low", "times_worked_on": 1, "risk_score": 0.3, "task_type": "staging", "deadline_hours": 60.0}),
    ("Far deadline, low skill auth", "teaching_mode", {"task_description": "Implement OAuth PKCE flow", "topic": "oauth_pkce", "skill_level": 18, "skill_confidence": 0.25, "familiarity": "low", "times_worked_on": 0, "risk_score": 0.35, "task_type": "personal", "deadline_hours": 96.0}),
    ("Moderate skill, moderate slack", "partial_assist", {"task_description": "Refactor WebSocket reconnect backoff", "topic": "websockets", "skill_level": 55, "skill_confidence": 0.5, "familiarity": "medium", "times_worked_on": 4, "risk_score": 0.45, "task_type": "staging", "deadline_hours": 18.0}),
    ("Moderate skill, staging API", "partial_assist", {"task_description": "Add optimistic locking to order updates", "topic": "sql_concurrency", "skill_level": 50, "skill_confidence": 0.4, "familiarity": "medium", "times_worked_on": 3, "risk_score": 0.55, "task_type": "staging", "deadline_hours": 20.0}),
    ("Medium familiarity, personal app", "partial_assist", {"task_description": "Add SSE streaming to chat UI", "topic": "server_sent_events", "skill_level": 58, "skill_confidence": 0.5, "familiarity": "medium", "times_worked_on": 5, "risk_score": 0.3, "task_type": "personal", "deadline_hours": 14.0}),
]


async def main() -> None:
    settings = get_settings()
    if not settings.has_api_key:
        print("ERROR: Set SARVAM_API_KEY in sarvam_service/.env to run eval_prism.py")
        sys.exit(1)

    client = SarvamClient(settings)
    prism_hits = 0
    rule_hits = 0
    latencies = []

    print("| Scenario | Expected | Rule Baseline | Sarvam Prism | P(choice) | Latency |")
    print("| --- | --- | --- | --- | --- | --- |")
    for name, expected, state in SCENARIOS:
        rule_mode, _ = deterministic_fallback_mode(
            skill_level=state["skill_level"],
            familiarity=state["familiarity"],
            risk_score=state["risk_score"],
            task_type=state["task_type"],
            deadline_hours=state["deadline_hours"],
        )
        res = await client.decide_teaching_mode(state)
        prism_mode = res["choice"]
        latencies.append(res["latency_ms"])
        if rule_mode == expected:
            rule_hits += 1
        if prism_mode == expected:
            prism_hits += 1
        print(
            f"| {name} | `{expected}` | `{rule_mode}` | `{prism_mode}` | "
            f"{res['choice_probability']:.2f} | {res['latency_ms']} ms |"
        )

    avg_ms = sum(latencies) / len(latencies)
    print(f"\nSummary: Rule={rule_hits}/{len(SCENARIOS)} | Prism={prism_hits}/{len(SCENARIOS)} | Avg Prism Latency={avg_ms:.1f} ms")


if __name__ == "__main__":
    asyncio.run(main())
