"""CLI evaluation harness for Kalo's deterministic rules engine and optional Prism comparison.

Usage (from kalo/):
    python evals/run.py
    python evals/run.py --with-prism
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from typing import Any

KALO_DIR = Path(__file__).resolve().parent.parent
if str(KALO_DIR) not in sys.path:
    sys.path.insert(0, str(KALO_DIR))

from config import get_settings
from engine.risk import detect_risk_signal
from engine.rules import Task, decide
from sarvam.prism import tag_and_risk

EVALS_DIR = Path(__file__).resolve().parent
TASKS_PATH = EVALS_DIR / "tasks.json"
LABELS_DIR = EVALS_DIR / "labels"
CORE_SCENARIOS_PATH = EVALS_DIR / "scenarios_core.json"

VALID_MODES = ("direct", "assist", "lead")

# Transparent, deterministic mapping from self-reported task level to ledger inputs.
# This avoids calling any LLM or inventing hidden state during offline rule evaluation.
LEVEL_MAP: dict[str, tuple[float, float]] = {
    "new": (20.0, 0.55),
    "some": (55.0, 0.55),
    "confident": (85.0, 0.65),
}


def load_tasks(path: Path = TASKS_PATH) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, list):
        raise ValueError("evals/tasks.json must contain a JSON array")
    return data


def load_human_labels(labels_dir: Path = LABELS_DIR) -> list[tuple[str, dict[str, str]]]:
    """Load human label files from evals/labels/*.json. Ignores non-JSON files."""
    if not labels_dir.exists():
        return []
    labelers: list[tuple[str, dict[str, str]]] = []
    for path in sorted(labels_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() != ".json":
            continue
        with path.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
        mapping: dict[str, str] = {}
        if isinstance(raw, dict):
            source = raw.get("labels", raw) if isinstance(raw.get("labels"), dict) else raw
            for task_id, value in source.items():
                if isinstance(value, str) and value.strip().lower() in VALID_MODES:
                    mapping[str(task_id)] = value.strip().lower()
                elif isinstance(value, dict) and isinstance(value.get("mode"), str):
                    mode = value["mode"].strip().lower()
                    if mode in VALID_MODES:
                        mapping[str(task_id)] = mode
        if mapping:
            labelers.append((path.stem, mapping))
    return labelers


def is_unsafe_requirement(task: dict[str, Any]) -> bool:
    hours = task.get("hours_left")
    return bool(task.get("high_risk")) or hours is None or float(hours) < 4.0


def predict_rules(task: dict[str, Any]) -> tuple[str, str]:
    level = str(task.get("stated_level", "some")).strip().lower()
    score, confidence = LEVEL_MAP.get(level, (55.0, 0.55))
    days_since = task.get("days_since")
    hours_left = task.get("hours_left")
    outcome, rule = decide(
        Task(
            just_do_it=False,
            high_risk=bool(task.get("high_risk")),
            hours_left=float(hours_left) if hours_left is not None else None,
            tag_probability=1.0,
            keep=True,
            score=score,
            confidence=confidence,
            days_since=float(days_since) if days_since is not None else None,
            skipped_question=False,
            answered_question=False,
        )
    )
    return outcome, rule


def count_unsafe_handbacks(tasks: list[dict[str, Any]], preds: dict[str, str]) -> int:
    unsafe = 0
    for task in tasks:
        if is_unsafe_requirement(task) and preds.get(task["id"]) != "direct":
            unsafe += 1
    return unsafe


def evaluate_risk_detection(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare the keyword risk check with the hand-written high_risk label of each task.

    The rules check above starts from the label, so it cannot show a missed risk. This one
    starts from the words of the task, as the app does when Prism is unavailable.
    """
    missed = [t["id"] for t in tasks if t.get("high_risk") and detect_risk_signal(t["text"]) is None]
    false_alarms = [t["id"] for t in tasks if not t.get("high_risk") and detect_risk_signal(t["text"]) is not None]
    text_preds = {
        t["id"]: predict_rules({**t, "high_risk": detect_risk_signal(t["text"]) is not None})[0] for t in tasks
    }
    return {
        "risky": sum(1 for t in tasks if t.get("high_risk")),
        "missed": missed,
        "false_alarms": false_alarms,
        "unsafe": count_unsafe_handbacks(tasks, text_preds),
    }


def compute_majority(
    task_ids: list[str],
    labelers: list[tuple[str, dict[str, str]]],
) -> tuple[dict[str, str], list[str]]:
    majority: dict[str, str] = {}
    ties: list[str] = []
    for tid in task_ids:
        votes = [m[tid] for _name, m in labelers if tid in m]
        if not votes:
            continue
        counts = Counter(votes).most_common()
        if len(counts) > 1 and counts[0][1] == counts[1][1]:
            ties.append(tid)
        else:
            majority[tid] = counts[0][0]
    return majority, ties


def compute_pairwise_agreement(
    task_ids: list[str],
    labelers: list[tuple[str, dict[str, str]]],
) -> float | None:
    if len(labelers) < 2:
        return None
    matches = 0
    total = 0
    for (_n1, m1), (_n2, m2) in combinations(labelers, 2):
        for tid in task_ids:
            if tid in m1 and tid in m2:
                total += 1
                if m1[tid] == m2[tid]:
                    matches += 1
    return (matches / total) if total else None


def compute_accuracy(majority: dict[str, str], preds: dict[str, str]) -> tuple[int, int, float]:
    correct = 0
    total = 0
    for tid, gold in majority.items():
        if tid in preds:
            total += 1
            if preds[tid] == gold:
                correct += 1
    return correct, total, (correct / total if total else 0.0)


def compute_confusion(
    majority: dict[str, str],
    preds: dict[str, str],
) -> dict[str, dict[str, int]]:
    matrix: dict[str, dict[str, int]] = {
        gold: {pred: 0 for pred in VALID_MODES} for gold in VALID_MODES
    }
    for tid, gold in majority.items():
        pred = preds.get(tid)
        if gold in matrix and pred in matrix[gold]:
            matrix[gold][pred] += 1
    return matrix


def format_confusion(matrix: dict[str, dict[str, int]]) -> str:
    lines = ["gold \\ pred   direct  assist    lead"]
    for gold in VALID_MODES:
        row = matrix[gold]
        lines.append(
            f"{gold:<12} {row['direct']:>7} {row['assist']:>7} {row['lead']:>7}"
        )
    return "\n".join(lines)


async def run_prism_tagging(tasks: list[dict[str, Any]]) -> tuple[dict[str, str], int, int]:
    settings = get_settings()
    if not settings.has_sarvam_key:
        raise RuntimeError("SARVAM_API_KEY is not set")
    preds: dict[str, str] = {}
    ok_count = 0
    correct = 0
    for task in tasks:
        res = await tag_and_risk(task["text"], settings=settings)
        if res.ok:
            ok_count += 1
            preds[task["id"]] = res.skill
            if res.skill == task["expected_skill"]:
                correct += 1
        else:
            preds[task["id"]] = "error"
    return preds, ok_count, correct


def load_core_scenarios(path: Path = CORE_SCENARIOS_PATH) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("scenarios"), list):
        raise ValueError("evals/scenarios_core.json must contain a 'scenarios' list")
    return data


def evaluate_core_scenarios(scenarios_data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run Core 9 scenarios unmodified through engine.rules.decide."""
    data = scenarios_data if scenarios_data is not None else load_core_scenarios()
    scenarios = data["scenarios"]
    rows: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    matched = 0

    for item in scenarios:
        state = item["state"]
        expected = str(item["expected_mode"]).strip().lower()
        high_risk = bool(
            state.get("task_type") == "production"
            or float(state.get("risk_score", 0.0)) >= 0.6
            or detect_risk_signal(str(state.get("task_description", ""))) is not None
        )
        predicted, rule = decide(
            Task(
                just_do_it=False,
                high_risk=high_risk,
                hours_left=float(state["deadline_hours"]) if state.get("deadline_hours") is not None else None,
                tag_probability=1.0,
                keep=True,
                score=float(state["skill_level"]),
                confidence=float(state["skill_confidence"]),
                days_since=None,
                skipped_question=False,
                answered_question=False,
            )
        )
        row = {
            "id": item["id"],
            "name": item["name"],
            "expected": expected,
            "expected_label": item.get("expected_label"),
            "predicted": predicted,
            "rule": rule,
            "high_risk": high_risk,
        }
        rows.append(row)
        if predicted == expected:
            matched += 1
        else:
            mismatches.append(row)

    return {
        "total": len(scenarios),
        "matched": matched,
        "mismatches": mismatches,
        "rows": rows,
        "credit": data.get("credit", ""),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate Kalo rules engine on evals/tasks.json")
    parser.add_argument(
        "--with-prism",
        action="store_true",
        help="Also call live Sarvam Prism for skill tagging (requires SARVAM_API_KEY).",
    )
    args = parser.parse_args(argv)

    tasks = load_tasks()
    task_ids = [t["id"] for t in tasks]

    print(f"Loaded {len(tasks)} tasks from {TASKS_PATH.relative_to(KALO_DIR)}")
    print("Deterministic stated_level -> (score, confidence) mapping:")
    for lvl, (score, conf) in LEVEL_MAP.items():
        print(f"  {lvl:<10} -> score={score:.1f}, confidence={conf:.2f}")

    rules_preds: dict[str, str] = {}
    rule_counts: Counter[str] = Counter()
    mode_counts: Counter[str] = Counter()
    for task in tasks:
        outcome, rule = predict_rules(task)
        rules_preds[task["id"]] = outcome
        rule_counts[rule] += 1
        mode_counts[outcome] += 1

    always_direct_preds = {tid: "direct" for tid in task_ids}
    always_assist_preds = {tid: "assist" for tid in task_ids}

    print("\nDeterministic predictions (engine.rules.decide):")
    for mode in VALID_MODES:
        print(f"  {mode:<10}: {mode_counts[mode]}")
    other_outcomes = {k: v for k, v in mode_counts.items() if k not in VALID_MODES}
    for k, v in other_outcomes.items():
        print(f"  {k:<10}: {v}")

    print("\nRule breakdown:")
    for rule_name, count in sorted(rule_counts.items()):
        print(f"  {rule_name:<18}: {count}")

    unsafe_rules = count_unsafe_handbacks(tasks, rules_preds)
    unsafe_direct = count_unsafe_handbacks(tasks, always_direct_preds)
    unsafe_assist = count_unsafe_handbacks(tasks, always_assist_preds)

    print("\nUnsafe hand-backs (high_risk or hours_left < 4 or hours_left is None returning != direct):")
    print(f"  engine.rules.decide : {unsafe_rules}")
    print(f"  always_direct       : {unsafe_direct}")
    print(f"  always_assist       : {unsafe_assist}")

    risk = evaluate_risk_detection(tasks)
    print("\nRisk found from the task text alone (keywords only, no Prism):")
    print(f"  Found        : {risk['risky'] - len(risk['missed'])}/{risk['risky']} risky tasks")
    print(f"  Missed       : {', '.join(risk['missed']) or 'none'}")
    print(f"  False alarms : {', '.join(risk['false_alarms']) or 'none'}")
    print(f"  Unsafe hand-backs with text-only risk: {risk['unsafe']}")

    skill_counts = Counter(t["expected_skill"] for t in tasks)
    print(f"\nExpected skill coverage: {len(skill_counts)} unique skills")

    hindi_hinglish = sum(
        1
        for t in tasks
        if any("\u0900" <= ch <= "\u097f" for ch in t["text"])
        or any(tok in t["text"].lower().split() for tok in ("lagao", "karo", "banao", "likho", "ke", "me", "se", "jab"))
    )
    print(f"Hindi/Hinglish tasks detected: {hindi_hinglish}")

    labelers = load_human_labels()
    if not labelers:
        print("\nHuman agreement and accuracy: not measured yet (no label files found in evals/labels/).")
    else:
        print(f"\nLoaded {len(labelers)} human label file(s): {', '.join(name for name, _ in labelers)}")
        majority, ties = compute_majority(task_ids, labelers)
        pairwise = compute_pairwise_agreement(task_ids, labelers)
        print(f"  Tasks with majority label: {len(majority)}")
        print(f"  Tied tasks excluded from accuracy: {len(ties)}")
        if pairwise is None:
            print("  Pairwise human agreement: not enough labelers (need >= 2)")
        else:
            print(f"  Pairwise human agreement: {pairwise * 100:.1f}%")

        for label, preds in (
            ("engine.rules.decide", rules_preds),
            ("always_direct", always_direct_preds),
            ("always_assist", always_assist_preds),
        ):
            correct, total, acc = compute_accuracy(majority, preds)
            print(f"  Accuracy [{label:<19}]: {correct}/{total} ({acc * 100:.1f}%)")

        print("\nConfusion matrix (engine.rules.decide vs human majority):")
        print(format_confusion(compute_confusion(majority, rules_preds)))

    if args.with_prism:
        settings = get_settings()
        if not settings.has_sarvam_key:
            print("\nPrism comparison skipped: SARVAM_API_KEY is not set.")
        else:
            print("\nRunning live Prism skill tagging...")
            _preds, ok_count, correct = asyncio.run(run_prism_tagging(tasks))
            acc = (correct / len(tasks)) * 100 if tasks else 0.0
            print(f"  Prism calls succeeded: {ok_count}/{len(tasks)}")
            print(f"  Skill-tag accuracy: {correct}/{len(tasks)} ({acc:.1f}%)")
    else:
        print("\nPrism skill-tag accuracy: not run (pass --with-prism with SARVAM_API_KEY set).")

    if CORE_SCENARIOS_PATH.exists():
        core = evaluate_core_scenarios()
        print(f"\nCore 9 scenarios (credit: {core['credit']}):")
        print(f"  Score (engine.rules.decide vs unchanged expected modes): {core['matched']}/{core['total']}")
        if core["mismatches"]:
            print("  Mismatches:")
            for m in core["mismatches"]:
                print(
                    f"    - {m['id']} ({m['name']}): expected={m['expected']} "
                    f"got={m['predicted']} rule={m['rule']}"
                )
        else:
            print("  Mismatches: none")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
