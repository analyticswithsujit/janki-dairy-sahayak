"""Intent and slot extraction for Hindi / English / Hinglish order utterances.

Two extractors share one output type:
* `rule_parse` — deterministic, offline, used in tests and as the fallback.
* `llm_parse`  — asks the LLM for JSON; any field it gets wrong is caught by validation downstream
  (unknown products are rejected by the catalog, quantities by the order tool).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from app.domain.catalog import alias_index, fold, normalise
from app.llm.client import LLM, parse_json

_DEV = str.maketrans("०१२३४५६७८९", "0123456789")

NUMBER_WORDS = {
    "ek": 1, "one": 1, "एक": 1, "do": 2, "two": 2, "दो": 2, "teen": 3, "three": 3, "तीन": 3,
    "char": 4, "chaar": 4, "four": 4, "चार": 4, "paanch": 5, "panch": 5, "five": 5, "पांच": 5, "पाँच": 5,
    "chhe": 6, "che": 6, "six": 6, "छह": 6, "छः": 6, "saat": 7, "seven": 7, "सात": 7,
    "aath": 8, "eight": 8, "आठ": 8, "nau": 9, "nine": 9, "नौ": 9, "das": 10, "ten": 10, "दस": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15, "thirty": 30, "forty": 40, "fifty": 50,
    "barah": 12, "baarah": 12, "बारह": 12, "pandrah": 15, "पंद्रह": 15, "bees": 20, "twenty": 20, "बीस": 20,
    "pachees": 25, "पच्चीस": 25, "tees": 30, "तीस": 30, "chalis": 40, "चालीस": 40, "pachas": 50, "पचास": 50,
    "aadha": 0.5, "adha": 0.5, "आधा": 0.5, "half": 0.5, "dedh": 1.5, "डेढ़": 1.5, "dhai": 2.5, "dhaai": 2.5,
    "ढाई": 2.5, "to": 2, "तो": 2, "sawa": 1.25, "सवा": 1.25, "pav": 0.25, "paav": 0.25, "पाव": 0.25,
}
# English numbers as Whisper writes them in Devanagari; like "तो", only quantities when a unit follows.
NUMBER_WORDS.update({"वन": 1, "टू": 2, "थ्री": 3, "प्री": 3, "फोर": 4, "फाइव": 5, "सिक्स": 6, "टेन": 10})
NUMBER_WORDS = {fold(k): v for k, v in NUMBER_WORDS.items()}   # all matching happens on folded text
_NUM_ALT = "|".join(sorted((re.escape(w) for w in NUMBER_WORDS), key=len, reverse=True))
UNIT_RE = (r"(?P<unit>kilo|kilos|kg|kgs|kilogram|किलो|केजी|के जी|gram|grams|gm|gms|g|ग्राम|packet|packets|pkt|pack|"
           r"पैकेत|पकेत|पाकेत)?")   # Devanagari forms are folded (ट -> त)
QTY_RE = re.compile(rf"(?<![\w.])(?P<num>\d+(?:\.\d+)?|{_NUM_ALT})(?!\w)\s*{UNIT_RE}(?!\w)")

CONFIRM = {"haan", "ha", "haa", "han", "yes", "yeah", "ok", "okay", "pakka", "theek", "thik", "bilkul", "confirm",
           "हाँ", "हां", "हा", "जी", "ठीक", "पक्का"}
DENY = {"nahi", "nahin", "na", "no", "mat", "नहीं", "नही", "ना"}
STATUS_WORDS = ("status", "kahan", "kab aayega", "kab tak", "kab milega", "kab aaega", "aaya nahi", "mera order",
                "my order", "orders", "मेरा ऑर्डर", "ऑर्डर कहाँ", "कब आएगा", "कब तक", "कब मिलेगा")
CANCEL_WORDS = ("cancel", "radd", "रद्द", "कैंसिल")
QUESTION_WORDS = ("kitna", "kitne", "kitni", "how many", "how much", "total", "kaun", "kaunse", "list", "which",
                  "sabse", "top", "pending", "कितना", "कितने", "कौन", "show", "dikhao", "batao", "बताओ")
GREETINGS = ("namaste", "namaskar", "hello", "hi", "pranam", "नमस्ते", "प्रणाम")
DELIVERY_WORDS = ("delivery", "deliver", "ghar", "bhej", "bhijwa", "home", "pahuncha", "pahucha", "my place",
                  "mere yahan", "mere pate", "घर", "भेज", "भिजवा", "पहुंचा", "पहुँचा", "पहुचा", "डिलीवर", "डिलिवर")
# Customer collects it: "khud le jaunga", "dukan se le lenge", "aakar le jayenge".
PICKUP_WORDS = ("pickup", "pick up", "khud", "le jaunga", "le jayenge", "le jaenge", "le lunga", "le lenge", "le jaungi",
                "aakar", "aa kar", "akar le", "dukan se", "dukaan se", "shop se", "collect",
                "खुद", "ले जाऊंगा", "ले जाऊँगा", "ले जाएंगे", "ले लेंगे", "ले लूंगा", "आकर", "आ कर", "दुकान से", "पिकअप")
# Short replies that accept the read-back. Matched as phrases, only when no product is named.
CONFIRM_PHRASES = ("theek hai", "thik hai", "sahi hai", "kar do", "kardo", "kar dijiye", "kar dijie", "kar dena",
                   "chalega", "done", "go ahead", "order kar", "place kar", "ठीक है", "सही है", "कर दो", "कर दीजिए",
                   "चलेगा")
DENY_PHRASES = ("rehne do", "rahne do", "rehne dijiye", "rahne dijiye", "mat karo", "mat kijiye", "nahi chahiye",
                "रहने दो", "रहने दीजिए", "मत करो", "नहीं चाहिए")
CONFIRM, DENY = {fold(w) for w in CONFIRM}, {fold(w) for w in DENY}
(STATUS_WORDS, CANCEL_WORDS, QUESTION_WORDS, GREETINGS, DELIVERY_WORDS, PICKUP_WORDS, CONFIRM_PHRASES,
 DENY_PHRASES) = (tuple(fold(w) for w in ws) for ws in (
    STATUS_WORDS, CANCEL_WORDS, QUESTION_WORDS, GREETINGS, DELIVERY_WORDS, PICKUP_WORDS, CONFIRM_PHRASES,
    DENY_PHRASES))
NOT_AN_ORDER = tuple(fold(w) for w in ("kitna", "kitne", "how many", "how much", "कितना", "sold", "bika"))
STATUS_NOT = tuple(fold(w) for w in ("kitne", "how many", "कितने"))


@dataclass
class ParsedLine:
    product: str
    qty: Decimal


@dataclass
class Parsed:
    # place_order | modify_order | confirm | deny | order_status | cancel_order | ask_data | smalltalk | unknown
    # modify_order: no product named, only a new date and/or pickup-delivery choice for the pending read-back
    intent: str
    lines: list[ParsedLine] = field(default_factory=list)
    due_date: date | None = None
    fulfilment: str | None = None
    order_id: int | None = None
    source: str = "rules"


def _qty(num: str, unit: str | None) -> Decimal:
    n = Decimal(num) if re.fullmatch(r"\d+(\.\d+)?", num) else Decimal(str(NUMBER_WORDS[num]))
    if unit in ("gram", "grams", "gm", "gms", "g", "ग्राम"):
        n = n / 1000
    return n


# Words that are only a quantity when a unit follows: "तो"/"to" (misheard "दो"), English numbers in Devanagari.
MISHEARD = {fold(w) for w in ("to", "तो", "वन", "टू", "थ्री", "प्री", "फोर", "फाइव", "सिक्स", "टेन")}


def _strong(m: re.Match) -> bool:
    """Digits, or a number word with a unit ("do kilo"), are unambiguous quantities."""
    return bool(re.fullmatch(r"\d+(\.\d+)?", m.group("num")) or m.group("unit"))


def _valid(m: re.Match) -> bool:
    return m.group("num") not in MISHEARD or bool(m.group("unit"))


_D2 = re.compile(fold(r"(?<!\w)(parson|parso|परसों|day after tomorrow)(?!\w)"))
_D1 = re.compile(fold(r"(?<!\w)(kal|कल|tomorrow)(?!\w)"))
_D0 = re.compile(fold(r"(?<!\w)(aaj|आज|today|abhi)(?!\w)"))
_DN = re.compile(fold(r"(?<!\w)(\d{1,2})\s*(tarikh|tareekh|तारीख|date|th|st|nd|rd)(?!\w)"))


def parse_date(text: str, today: date) -> date | None:
    t = fold(normalise(text).translate(_DEV))
    if _D2.search(t):
        return today + timedelta(days=2)
    if _D1.search(t):
        return today + timedelta(days=1)
    if _D0.search(t):
        return today
    m = _DN.search(t)
    if m:
        day = int(m.group(1))
        y, mo = today.year, today.month
        if day < today.day:
            mo, y = (1, y + 1) if mo == 12 else (mo + 1, y)
        try:
            return date(y, mo, day)
        except ValueError:
            return None
    return None


def _has(t: str, phrases: tuple[str, ...]) -> bool:
    return any(re.search(rf"(?<!\w){re.escape(w)}", t) for w in phrases)


def fulfilment_of(t: str) -> str | None:
    """'delivery', 'pickup' or None from folded text. Pickup wins when both appear ("ghar nahi, khud le jaunga")."""
    if _has(t, PICKUP_WORDS):
        return "pickup"
    if _has(t, DELIVERY_WORDS):
        return "delivery"
    return None


def rule_parse(text: str, products: list[dict], today: date) -> Parsed:
    t = fold(normalise(text).translate(_DEV))   # one canonical, phonetically folded form
    words = set(t.split())
    # Product mentions, longest alias first, non-overlapping
    taken: list[tuple[int, int, dict]] = []
    for alias, p in alias_index(products):
        if not alias:
            continue
        for m in re.finditer(rf"(?<!\w){re.escape(alias)}(?!\w)", t):
            if all(m.end() <= s or m.start() >= e for s, e, _ in taken):
                taken.append((m.start(), m.end(), p))
    taken.sort(key=lambda x: x[0])

    order_id = None
    m = re.search(fold(r"(?:order|ऑर्डर)\s*(?:no|number|नंबर|#)?\s*(\d+)"), t)
    if m:
        order_id = int(m.group(1))

    if any(w in t for w in CANCEL_WORDS):
        return Parsed("cancel_order", order_id=order_id)
    if taken and not any(q in t for q in NOT_AN_ORDER):
        lines = []
        prev_end = 0
        for i, (s, e, p) in enumerate(taken):
            seg = t[prev_end:s]
            # A bare number word ("do") only counts right before the product: "ghee de do" is not 2 kg.
            before = [m for m in QTY_RE.finditer(seg)
                      if _valid(m) and (_strong(m) or not seg[m.end():].strip())]
            nxt = taken[i + 1][0] if i + 1 < len(taken) else len(t)
            after = next((m for m in QTY_RE.finditer(t[e:nxt]) if _strong(m) and _valid(m)), None)
            if before:
                mm = before[-1]
            elif after:
                mm = after
            else:
                mm = None
            qty = _qty(mm.group("num"), mm.group("unit")) if mm else Decimal(1)
            lines.append(ParsedLine(p["sku"], qty))
            prev_end = e + (after.end() if (after and not before) else 0)
        return Parsed("place_order", lines, parse_date(t, today) or today, fulfilment_of(t))
    status = any(w in t for w in STATUS_WORDS) and not any(q in t for q in STATUS_NOT)
    deny = bool(words & DENY) and len(words) <= 4 or _has(t, DENY_PHRASES)
    ful, due = fulfilment_of(t), parse_date(t, today)
    question = any(q in t for q in QUESTION_WORDS) or text.strip().endswith("?")
    if not status and not question and (ful or (due and not deny)) and len(words) <= 12:
        return Parsed("modify_order", due_date=due, fulfilment=ful)
    if deny:
        return Parsed("deny")
    if (words & CONFIRM and len(words) <= 5) or (_has(t, CONFIRM_PHRASES) and len(words) <= 6):
        return Parsed("confirm")
    if status:
        return Parsed("order_status", order_id=order_id)
    if question:
        return Parsed("ask_data")
    if words & set(GREETINGS):
        return Parsed("smalltalk")
    return Parsed("unknown")


LLM_NLU_PROMPT = """You extract a dairy-shop customer's intent. Products: {products}.
Today is {today}. Return JSON only:
{{"intent": "place_order|modify_order|confirm|deny|order_status|cancel_order|ask_data|smalltalk|unknown",
  "lines": [{{"product": "<product name as spoken>", "qty": <number>, "unit": "kg|g|packet"}}],
  "due_date": "YYYY-MM-DD or null", "fulfilment": "pickup|delivery|null", "order_id": <int or null>}}
'kal' means tomorrow. 'aadha' = 0.5, 'dedh' = 1.5, 'dhai' = 2.5, 'pav' = 0.25 kg.
modify_order = no product named, only a new day or pickup/delivery for the order just read back
("ghar par bhej dijiye", "parso chahiye"). confirm = accepting it ("haan", "theek hai", "kar do").
For "product", write the exact name from the product list that the customer means, also when they use
another word for it ("cottage cheese" -> Fresh paneer, "white butter" -> White makhan (fresh));
if nothing in the list matches, write what they said. Never add prices or totals."""


def llm_parse(llm: LLM, text: str, products: list[dict], today: date) -> Parsed | None:
    names = ", ".join(sorted({p["name_en"] for p in products}))
    data = parse_json(llm.chat(LLM_NLU_PROMPT.format(products=names, today=today.isoformat()), text,
                               json_mode=True, temperature=0.0))
    if not data or data.get("intent") not in {"place_order", "modify_order", "confirm", "deny", "order_status",
                                                "cancel_order", "ask_data", "smalltalk", "unknown"}:
        return None
    try:
        lines = []
        for ln in data.get("lines") or []:
            q = Decimal(str(ln["qty"]))
            if ln.get("unit") == "g":
                q = q / 1000
            lines.append(ParsedLine(str(ln["product"]), q))
        due = date.fromisoformat(data["due_date"]) if data.get("due_date") else None
        oid = int(data["order_id"]) if data.get("order_id") else None
    except (KeyError, ValueError, TypeError, ArithmeticError):
        return None
    ful = data.get("fulfilment") if data.get("fulfilment") in ("pickup", "delivery") else None
    return Parsed(data["intent"], lines, due or (today if lines else None), ful, oid, source="llm")
