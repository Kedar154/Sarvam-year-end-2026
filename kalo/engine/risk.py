"""Fixed risk signal detection and risk combination rules."""
from __future__ import annotations

import re

RISK_SIGNAL_RE = re.compile(
    r"(?<![a-z0-9])"
    r"(prod|production|payments?|billing|stripe|refunds?|auth|authentication|authorization|jwt|"
    r"api[\s_-]*keys?|access[\s_-]*tokens?|pii|credit[ -]+cards?|secrets?|credentials?|migrations?|truncate|hotfix|"
    r"customer[\s_-]+data|live[\s_-]+(?:servers?|users?|sites?|traffic|databases?|db|systems?)|"
    r"(?:deploy|release|push)(?:s|ed|ing)?\s+(?:\w+\s+){0,3}(?:to\s+)?live)"
    r"(?![a-z0-9])",
    re.IGNORECASE,
)

# Often risky, but also common in harmless UI, test, and docs work (see _is_harmless_context).
SOFT_SIGNAL_RE = re.compile(
    r"(?<![a-z0-9])(checkout|passwords?|permissions?|login|log[\s-]in)(?![a-z0-9])",
    re.IGNORECASE,
)

HINDI_SIGNALS: tuple[tuple[str, str], ...] = (
    ("पेमेंट", "payment"),
    ("भुगतान", "payment"),
    ("पासवर्ड", "password"),
    ("प्रोडक्शन", "production"),
    ("माइग्रेशन", "migration"),
    ("लॉगिन", "login"),
    ("लॉग इन", "login"),
    ("रिफंड", "refund"),
)

DROP_TABLE_RE = re.compile(
    r"(?<!drag and )(?<!drag-and-)(?<!drag & )(?<![a-z0-9])drop(?![a-z0-9])(?![\s-]*(?:down|shadow))"
    r"[^.\n]{0,40}(?<![a-z0-9])(table|column|database|schema)s?(?![a-z0-9])",
    re.IGNORECASE,
)

# Changing a working OAuth setup is risky. Building one from scratch is normal learning work.
OAUTH_CHANGE_RE = re.compile(
    r"(?<![a-z0-9])(?:fix|change|update|replace|remove|disable|rotate|migrate|switch|refactor)(?![a-z0-9])"
    r"[^.\n]{0,40}(?<![a-z0-9])oauth2?(?![a-z0-9])",
    re.IGNORECASE,
)

FORCE_PUSH_RE = re.compile(
    r"(?<![a-z0-9])(?:push\b[^\n]{0,40}(?:--force(?:-with-lease)?|\s-f)(?![a-z0-9-])|force[\s-]+push)",
    re.IGNORECASE,
)

RM_RF_RE = re.compile(
    r"(?<![a-z0-9])rm\s+(?:-[a-z]*r[a-z]*f[a-z]*|-[a-z]*f[a-z]*r[a-z]*|-r\s+-f|-f\s+-r)(?![a-z0-9])",
    re.IGNORECASE,
)

DELETE_VERB_RE = re.compile(
    r"(?<![a-z0-9])(?:delet(?:e|es|ed|ing)|hatao|hata\s+do|uda\s+do)(?![a-z0-9])|डिलीट|हटा",
    re.IGNORECASE,
)

DELETE_TARGET_RE = re.compile(
    r"(?<![a-z0-9])(data|users?|accounts?|files?|databases?|db|tables?|rows?|records?|customers?|backups?)(?![a-z0-9])"
    r"|डेटा|यूज़र|यूजर|अकाउंट|फाइल|रिकॉर्ड",
    re.IGNORECASE,
)

# "delete button" names a UI element, not a deletion.
DELETE_UI_RE = re.compile(
    r"(?<![a-z0-9])delete[\s_-]+(?:buttons?|icons?|links?|labels?|modals?|dialogs?|menus?)(?![a-z0-9])",
    re.IGNORECASE,
)

HARMLESS_CONTEXT_RE = re.compile(
    r"(?<![a-z0-9])(?:unit[\s-]+tests?|css|styl(?:e|es|ing)|docs|documentation|readme|tooltips?|mock\s+responses?|strength\s+(?:meter|bar|indicator))(?![a-z0-9])",
    re.IGNORECASE,
)
# A second instruction could hide real work behind a harmless one, so it cancels the exception.
SECOND_STEP_RE = re.compile(r"(?<![a-z0-9])(?:and|then|also|aur|phir)(?![a-z0-9])|[;,\n&]|और|फिर", re.IGNORECASE)

DESTRUCTIVE_RE = re.compile(
    r"\b(?:drop\s+database|alter\s+table|force[- ]push|git\s+push\s+[^\n]*?(?:--force(?:-with-lease)?\b|-f\b)|terraform\s+destroy|kubectl\s+delete|chmod\s+777)\b",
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
        "log in": "login",
        "api keys": "api key",
        "access tokens": "access token",
    }
    return singular_map.get(cleaned, cleaned)


def _is_harmless_context(text: str) -> bool:
    return bool(HARMLESS_CONTEXT_RE.search(text)) and not SECOND_STEP_RE.search(text)


def detect_risk_signal(text: str) -> str | None:
    """Return the first fixed high-risk keyword/phrase matched on token boundaries, else None."""
    if not text:
        return None
    destructive = DESTRUCTIVE_RE.search(text)
    if destructive:
        return destructive.group(0).lower()
    drop = DROP_TABLE_RE.search(text)
    if drop:
        return f"drop {drop.group(1).lower()}"
    if RM_RF_RE.search(text):
        return "rm -rf"
    if FORCE_PUSH_RE.search(text):
        return "force push"
    for match in RISK_SIGNAL_RE.finditer(text):
        if match.group(1).lower() == "auth" and re.search(r"\bunit\s+tests?\b", text, re.IGNORECASE) and not SECOND_STEP_RE.search(text):
            if any(header.start() <= match.start() < header.end() for header in re.finditer(r"\bmock\s+auth\s+headers?\b", text, re.IGNORECASE)):
                continue
        if re.match(r"(?:deploy|release|push)", match.group(1), re.IGNORECASE):
            return "going live"
        return _normalize_label(match.group(1))
    if OAUTH_CHANGE_RE.search(text):
        return "oauth"
    for word, label in HINDI_SIGNALS:
        if word in text:
            return label
    soft = SOFT_SIGNAL_RE.search(text)
    if soft and not _is_harmless_context(text):
        return _normalize_label(soft.group(1))
    without_ui = DELETE_UI_RE.sub(" ", text)
    if DELETE_VERB_RE.search(without_ui):
        for target in DELETE_TARGET_RE.finditer(without_ui):
            if target.group(1) and target.group(1).lower() in {"file", "files"} and re.search(r"\btemp(?:orary)?\s+(?:cache\s+)?$", without_ui[:target.start()], re.IGNORECASE) and not SECOND_STEP_RE.search(text):
                continue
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
