"""Product lookup by SKU or by spoken alias (Hindi, English, Hinglish)."""
from __future__ import annotations

import re
import unicodedata

import psycopg


def normalise(text: str) -> str:
    t = unicodedata.normalize("NFC", text).lower()
    t = re.sub(r"[^\w\s.\u0900-\u097f]", " ", t)
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)         # keep decimal points like 1.5, drop other dots
    return re.sub(r"\s+", " ", t).strip()


# Phonetic folding for Devanagari, learned from the STT eval: Whisper often drops aspiration ("घी" -> "गी"),
# swaps retroflex and dental ("ढाई" -> "दाई"), sibilants ("शादी" -> "सादी"), vowel length ("चाहिए" -> "चाहीए")
# and nasalisation ("पांच" -> "पाच"). Matching is done on this folded form on both sides.
_FOLD_MAP = str.maketrans({
    "घ": "ग", "ध": "द", "भ": "ब", "ख": "क", "छ": "च", "झ": "ज", "ठ": "त", "ढ": "द", "फ": "प", "थ": "त",
    "ट": "त", "ड": "द", "ण": "न", "श": "स", "ष": "स", "ी": "ि", "ू": "ु",
    "\u093c": None, "ं": None, "ँ": None,   # nukta, anusvara, candrabindu
})


def fold(text: str) -> str:
    return text.translate(_FOLD_MAP)


def load_products(conn: psycopg.Connection) -> list[dict]:
    return conn.execute(
        "select id, sku, item, name_en, name_hi, aliases, unit, price_paise, stock_qty, no_advance_max_qty, "
        "min_qty, qty_step from products where active order by id").fetchall()


def alias_index(products: list[dict]) -> list[tuple[str, dict]]:
    """(alias, product) pairs, longest alias first so 'malai paneer' beats 'paneer'."""
    pairs = []
    for p in products:
        for a in {*p["aliases"], p["name_en"], p["name_hi"], p["sku"]}:
            pairs.append((fold(normalise(a)), p))
    return sorted(pairs, key=lambda x: -len(x[0]))


def resolve(ref: str, products: list[dict]) -> dict | None:
    n = fold(normalise(ref))
    for p in products:
        if p["sku"].lower() == normalise(ref):
            return p
    for alias, p in alias_index(products):
        if alias and (n == alias or re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", n)):
            return p
    return None
