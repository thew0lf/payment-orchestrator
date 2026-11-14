"""Removes card and bank data before anything reaches a model (ADR 13).

Runs on every user message and every tool result. Bedrock Guardrails check again on the model
side; this layer means a card number never leaves the platform in the first place.
"""
from __future__ import annotations

import re
from typing import Any

MASK = "[redacted]"
_DIGITS = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_CVV = re.compile(r"(?i)\b(cvv2?|cvc2?|cid|security code)\b\s*[:=#]?\s*\d{3,4}\b")
_ACCOUNT = re.compile(r"(?i)\b(account|acct|routing|aba|iban)\b\s*(number|no\.?|#)?\s*[:=#]?\s*[A-Z0-9 ]{6,34}\b")
_SENSITIVE_KEYS = {"pan", "card_number", "cardnumber", "number", "cvv", "cvc", "account_number", "accountnumber", "routing_number", "routingnumber", "iban"}


def luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def text(s: str) -> str:
    def card(m: re.Match) -> str:
        digits = re.sub(r"\D", "", m.group(0))
        return MASK if 13 <= len(digits) <= 19 and luhn(digits) else m.group(0)

    s = _DIGITS.sub(card, s)
    s = _CVV.sub(lambda m: f"{m.group(1)} {MASK}", s)
    return _ACCOUNT.sub(lambda m: f"{m.group(1)} {MASK}", s)


def value(v: Any) -> Any:
    """Redacts a JSON-like value: sensitive keys are dropped, strings are scanned."""
    if isinstance(v, dict):
        return {k: (MASK if k.lower().replace("-", "_") in _SENSITIVE_KEYS else value(x)) for k, x in v.items()}
    if isinstance(v, list):
        return [value(x) for x in v]
    if isinstance(v, str):
        return text(v)
    return v
