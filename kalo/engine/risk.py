"""Fixed risk signal detection and risk combination rules."""
from __future__ import annotations

import re

RISK_SIGNAL_RE = re.compile(
    r"(?<![a-z0-9])"
    r"(prod|production|payments?|billing|auth|secrets?|credentials?|migrations?|delete|drop[\s_-]+table|customer[\s_-]+data)"
    r"(?![a-z0-9])",
    re.IGNORECASE,
)


def _normalize_label(token: str) -> str:
    cleaned = re.sub(r"[\s_-]+", " ", token.strip().lower())
    singular_map = {
        "payments": "payment",
        "secrets": "secret",
        "credentials": "credential",
        "migrations": "migration",
    }
    return singular_map.get(cleaned, cleaned)


def detect_risk_signal(text: str) -> str | None:
    """Return the first fixed high-risk keyword/phrase matched on token boundaries, else None."""
    if not text:
        return None
    match = RISK_SIGNAL_RE.search(text)
    if not match:
        return None
    return _normalize_label(match.group(1))


def combine_risk(
    user_risk: bool,
    text: str,
    prism_high_risk: bool,
    user_lowered: bool = False,
) -> tuple[bool, str | None]:
    """Combine user risk toggle, fixed keyword signals, and Prism harm flag.

    Models can only raise risk, never lower it. Only an explicit user action
    setting user_lowered=True can keep risk low despite signals or model flags.
    """
    if user_risk:
        return True, "marked high risk by you"
    if user_lowered:
        return False, None
    signal = detect_risk_signal(text)
    if signal is not None:
        return True, f"mentions {signal}"
    if prism_high_risk:
        return True, "flagged as risky"
    return False, None
