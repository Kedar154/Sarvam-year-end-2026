"""Tests for Kalo core 9-scenario eval integration."""
from __future__ import annotations

import json
import sys
from pathlib import Path

KALO_DIR = Path(__file__).resolve().parent.parent
if str(KALO_DIR) not in sys.path:
    sys.path.insert(0, str(KALO_DIR))

from evals.run import CORE_SCENARIOS_PATH, evaluate_core_scenarios, load_core_scenarios


def test_core_scenarios_file_keeps_expected_modes() -> None:
    raw = json.loads(CORE_SCENARIOS_PATH.read_text(encoding="utf-8"))
    assert "kalo" in raw.get("credit", "").lower()
    assert raw.get("source") == "kalo/evals/scenarios_core.json"
    scenarios = raw["scenarios"]
    assert len(scenarios) == 9
    mode_map = {"direct_helping": "direct", "partial_assist": "assist", "teaching_mode": "lead"}
    for item in scenarios:
        assert item["expected_mode"] == mode_map[item["expected_label"]]


def test_core_scenarios_run_through_engine_rules() -> None:
    data = load_core_scenarios()
    res = evaluate_core_scenarios(data)
    assert res["total"] == 9
    assert res["matched"] + len(res["mismatches"]) == 9
    assert len(res["rows"]) == 9
    for m in res["mismatches"]:
        assert m["predicted"] != m["expected"]
        assert m["rule"] in {
            "override",
            "high_risk",
            "urgent",
            "skipped_question",
            "unsure_skill",
            "not_kept",
            "low_confidence",
            "strong",
            "learn",
            "practise",
        }
    assert res["matched"] == 6
    assert {m["id"] for m in res["mismatches"]} == {"b04", "b05", "b06"}
    assert all(m["rule"] == "low_confidence" and m["predicted"] == "ask_level" for m in res["mismatches"])
