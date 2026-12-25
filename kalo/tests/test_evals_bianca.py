"""Tests for Bianca's 9-scenario eval integration (read-only, unchanged expectations)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

KALO_DIR = Path(__file__).resolve().parent.parent
if str(KALO_DIR) not in sys.path:
    sys.path.insert(0, str(KALO_DIR))

from evals.run import BIANCA_SCENARIOS_PATH, evaluate_bianca_scenarios, load_bianca_scenarios


def test_bianca_scenarios_file_keeps_expected_modes_and_credit() -> None:
    raw = json.loads(BIANCA_SCENARIOS_PATH.read_text(encoding="utf-8"))
    assert "bianca" in raw.get("credit", "").lower()
    assert raw.get("source") == "origin/bianca:sarvam_service/eval_prism.py"
    scenarios = raw["scenarios"]
    assert len(scenarios) == 9
    mode_map = {"direct_helping": "direct", "partial_assist": "assist", "teaching_mode": "lead"}
    for item in scenarios:
        assert item["expected_mode"] == mode_map[item["expected_bianca"]]


def test_bianca_scenarios_run_through_engine_rules_honestly() -> None:
    data = load_bianca_scenarios()
    res = evaluate_bianca_scenarios(data)
    assert res["total"] == 9
    assert res["matched"] + len(res["mismatches"]) == 9
    assert len(res["rows"]) == 9
    # Every mismatch must record the exact engine.rules.decide rule that caused it.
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
    # Expected real result with unmodified rules: 6/9 (b04, b05, b06 have confidence < 0.40 -> ask_level/low_confidence)
    assert res["matched"] == 6
    assert {m["id"] for m in res["mismatches"]} == {"b04", "b05", "b06"}
    assert all(m["rule"] == "low_confidence" and m["predicted"] == "ask_level" for m in res["mismatches"])
