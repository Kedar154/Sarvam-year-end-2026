"""Fixed risk signal detection and risk combination rules."""
from __future__ import annotations

import re

RISK_SIGNAL_RE = re.compile(
    r"(?<![a-z0-9])"
    r"(prod|production|payments?|billing|stripe|checkout|refunds?|auth|secrets?|credentials?|passwords?|permissions?|migrations?|truncate|customer[\s_-]+data)"
    r"(?![a-z0-9])",
    re.IGNORECASE,
)

DROP_TABLE_RE = re.compile(
    r"(?<![a-z0-9])drop(?![a-z0-9])[^.\n]{0,40}(?<![a-z0-9])table(?![a-z0-9])",
    re.IGNORECASE,
)

RM_RF_RE = re.compile(
    r"(?<![a-z0-9])rm\s+(?:-[a-z]*r[a-z]*f[a-z]*|-[a-z]*f[a-z]*r[a-z]*|-r\s+-f|-f\s+-r)(?![a-z0-9])",
    re.IGNORECASE,
)

DELETE_VERB_RE = re.compile(
    r"(?<![a-z0-9])delet(?:e|es|ed|ing)(?![a-z0-9])",
    re.IGNORECASE,
)

DELETE_TARGET_RE = re.compile(
    r"(?<![a-z0-9])(data|users?|accounts?|files?|databases?|db|tables?|rows?|records?|customers?|backups?)(?![a-z0-9])",
    re.IGNORECASE,
)


def _normalize_label(token: str) -> str:
    cleaned = re.sub(r"[\s_-]+", " ", token.strip().lower())
    singular_map = {
        "payments": "payment",
        "refunds": "refund",
        "secrets": "secret",
        "credentials": "credential",
        "passwords": "password",
        "permissions": "permission",
        "migrations": "migration",
    }
    return singular_map.get(cleaned, cleaned)


def detect_risk_signal(text: str) -> str | None:
    """Return the first fixed high-risk keyword/phrase matched on token boundaries, else None."""
    if not text:
        return None
    if DROP_TABLE_RE.search(text):
        return "drop table"
    if RM_RF_RE.search(text):
        return "rm -rf"
    match = RISK_SIGNAL_RE.search(text)
    if match:
        return _normalize_label(match.group(1))
    if DELETE_VERB_RE.search(text) and DELETE_TARGET_RE.search(text):
        return "delete data"
    return None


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
