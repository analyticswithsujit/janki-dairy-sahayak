"""Number check: every number in an LLM reply must exist in the DB facts it was given (ADR-0003)."""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

_DEVANAGARI = str.maketrans("०१२३४५६७८९", "0123456789")
# Fraction words that people say for quantities. Plain number words ("do", "teen") are not checked
# because they collide with ordinary words; the prompt tells the model to write numbers as digits.
_FRACTION_WORDS = {"dedh": Decimal("1.5"), "डेढ़": Decimal("1.5"), "dhai": Decimal("2.5"),
                   "dhaai": Decimal("2.5"), "ढाई": Decimal("2.5"), "aadha": Decimal("0.5"),
                   "adha": Decimal("0.5"), "आधा": Decimal("0.5"), "sawa": Decimal("1.25"), "सवा": Decimal("1.25")}
_NUM = re.compile(r"(?<![\w.])\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def extract_numbers(text: str) -> list[Decimal]:
    t = text.translate(_DEVANAGARI)
    nums = []
    for m in _NUM.finditer(t):
        try:
            nums.append(Decimal(m.group().replace(",", "")))
        except InvalidOperation:
            continue
    low = t.lower()
    for w, v in _FRACTION_WORDS.items():
        if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", low):
            nums.append(v)
    return nums


def allowed_numbers(facts) -> set[Decimal]:
    out: set[Decimal] = set()

    def add(v) -> None:
        try:
            out.add(Decimal(str(v)).normalize())
        except InvalidOperation:
            pass

    def walk(key: str, v) -> None:
        if isinstance(v, bool) or v is None:
            return
        if isinstance(v, dict):
            for k, x in v.items():
                walk(str(k), x)
        elif isinstance(v, list | tuple):
            for x in v:
                walk(key, x)
        elif isinstance(v, int | float | Decimal):
            add(v)
            if key.endswith("_paise"):
                add(Decimal(v) / 100)
        elif isinstance(v, date | datetime):
            add(v.day), add(v.month), add(v.year)
        elif isinstance(v, str):
            s = v.strip()
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", s):
                d = date.fromisoformat(s[:10])
                add(d.day), add(d.month), add(d.year)
            elif re.fullmatch(r"-?\d+(\.\d+)?", s):
                add(s)
                if key.endswith("_paise"):
                    add(Decimal(s) / 100)
            else:
                for n in extract_numbers(s):  # numbers inside names, e.g. "Bread (400 g)"
                    add(n)
    walk("", facts)
    return out


def ungrounded_numbers(reply: str, facts) -> list[Decimal]:
    allowed = allowed_numbers(facts)
    return [n for n in extract_numbers(reply) if n.normalize() not in allowed]


def is_grounded(reply: str, facts) -> bool:
    return not ungrounded_numbers(reply, facts)
