"""Grounded reply writer: templates are the source of truth; the LLM may only rephrase them.

`phrase()` asks the LLM to rewrite the template warmly in the customer's language, then runs the
number check. If the LLM adds, drops or changes any number, the template is used instead.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date

from app.domain.money import fmt_qty, rupees
from app.llm.client import LLM
from app.llm.grounding import ungrounded_numbers

SHOP = "Janki Ghee Bhandar"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

STYLE = (
    "You are Janki Dairy Sahayak, the voice assistant of Janki Ghee Bhandar, a family dairy shop in Patna. "
    "Speak like a warm, respectful family shopkeeper (use 'ji'). Reply in the customer's language "
    "(Hindi in Devanagari, English, or Hinglish in Latin script). Keep it short enough to be spoken. "
    "RULES: use ONLY the facts given. Write every number as digits exactly as it appears in the draft. "
    "Never add, change, round or compute a number. Never invent prices, dates, discounts or stock."
)


def fmt_date(d: str | date) -> str:
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{d.day} {MONTHS[d.month - 1]}"


def _lines(lines: list[dict]) -> str:
    return ", ".join(f"{fmt_qty(ln['qty'], ln['unit'])} {ln['name_en']} ({rupees(int(ln['line_total_paise']))})"
                     for ln in lines)


def _advance_reason(reasons: list[str]) -> str:
    if "event" in reasons:
        return "event order"
    if any(r.startswith("bulk") for r in reasons):
        return "bada order"
    if "low_trust" in reasons:
        return "pichhle orders ke hisaab se"
    return ""


def template(intent: str, f: dict) -> str:
    if intent == "quote_readback":
        s = (f"{f['customer_name']} ji, aapka order: {_lines(f['lines'])}. Kul {rupees(f['total_paise'])}, "
             f"{fmt_date(f['due_date'])} ko {'delivery' if f['fulfilment'] == 'delivery' else 'pickup'}")
        if f.get("delivery_address"):
            s += f" is pate par: {f['delivery_address']}."
        else:
            s += "."
        note = f.get("delivery_note")
        if note:
            s += (f" {note['locality']} ({note['distance_km']} km) tak delivery nahi hoti, delivery {note['radius_km']} km "
                  f"tak hai, isliye dukaan se pickup rakha hai." if note["distance_km"] else
                  f" {note['locality']} abhi hamari delivery list mein nahi hai, isliye dukaan se pickup rakha hai.")
        if f["advance_required_paise"]:
            s += (f" Yeh {_advance_reason(f['advance_reasons'])} hai, isliye {rupees(f['advance_required_paise'])} "
                  f"advance dena hoga.")
        return s + " Order pakka karein? Haan ya nahi boliye."
    if intent == "order_confirmed":
        s = f"Dhanyavaad ji! Order number {f['id']} pakka ho gaya, {fmt_date(f['due_date'])} ke liye."
        if f.get("advance_required_paise"):
            s += f" {rupees(f['advance_required_paise'])} advance dukaan par ya UPI se de dijiye."
        return s
    if intent == "order_cancelled":
        return f"Theek hai ji, order number {f['id']} cancel kar diya gaya."
    if intent == "quote_discarded":
        return "Koi baat nahi ji, order nahi lagaya. Aur kuch chahiye to boliye."
    if intent == "order_status":
        if not f["orders"]:
            return "Abhi aapka koi order nahi hai ji."
        parts = [f"order {o['id']}: {o['status'].replace('_', ' ')}, {fmt_date(o['due_date'])}, "
                 f"{rupees(o['total_paise'])}" for o in f["orders"][:3]]
        return "Aapke orders: " + "; ".join(parts) + "."
    if intent == "data_answer":
        rows = f["rows"]
        if not rows:
            return "Is sawal ka koi record nahi mila ji."
        if len(rows) == 1 and len(rows[0]) == 1:
            (k, v), = rows[0].items()
            return f"{k.replace('_', ' ')}: {v}."
        cols = list(rows[0].keys())
        body = "; ".join(", ".join(f"{c.replace('_', ' ')} {r[c]}" for c in cols) for r in rows[:5])
        more = f" (aur {len(rows) - 5} rows)" if len(rows) > 5 else ""
        return body + more + "."
    if intent == "reminder":
        return (f"Namaste {f['customer_name']} ji, {SHOP} se. Kal {fmt_date(f['due_date'])} ke liye aapka order "
                f"number {f['order_id']} ({_lines(f['lines'])}) taiyaar ho raha hai. Kul {rupees(f['total_paise'])}. "
                f"Pakka karne ke liye HAAN likhiye, cancel ke liye NAHI.")
    if intent == "call_script":
        adv = (f" {rupees(f['advance_paid_paise'])} advance mil chuka hai." if f.get("advance_paid_paise")
               else "")
        return (f"Namaste {f['customer_name']} ji, main {SHOP} se bol raha hoon. Aaj {fmt_date(f['due_date'])} "
                f"ke liye aapka order hai: {_lines(f['lines'])}, kul {rupees(f['total_paise'])}.{adv} "
                f"Kal do baar WhatsApp par yaad dilaya tha, jawab nahi aaya to socha khud pooch loon. "
                f"Sab theek hai na ji? Order pakka rakhein, ya kuch badalna hai? Aapke liye taaza maal alag rakha hai.")
    if intent == "error":
        return ERRORS.get(f["code"], "Maaf kijiye ji, kuch gadbad ho gayi. Dobara boliye?")
    if intent == "smalltalk":
        return ("Namaste ji! Main Janki Dairy Sahayak hoon. Ghee, makhan, butter, paneer ya bread ka order "
                "boliye, jaise 'kal ke liye 2 kilo ghee'.")
    if intent == "not_understood":
        return "Maaf kijiye ji, samajh nahi aaya. Item aur matra boliye, jaise '1 kilo paneer'."
    raise KeyError(intent)


ERRORS = {
    "unknown_product": "Yeh item hamare paas nahi hai ji. Hum ghee, makhan, butter, paneer aur bread rakhte hain.",
    "qty_too_small": "Itni kam matra nahi de paayenge ji, thoda zyada boliye.",
    "qty_too_large": "Itna bada order phone par baat karke lagayenge ji, dukaan par call kijiye.",
    "out_of_stock": "Aaj itna stock nahi hai ji. Kal ke liye order kar dein?",
    "past_date": "Yeh tareekh beet chuki hai ji. Aaj ya aage ki tareekh boliye.",
    "quote_expired": "Order ki baat purani ho gayi ji, ek baar phir se boliye.",
    "no_pending_quote": "Ji boliye, kya chahiye? Jaise '1 kilo paneer' ya 'kal 2 kilo ghee ghar bhej dijiye'.",
    "forbidden": "Maaf kijiye ji, yeh aapke account se nahi ho sakta.",
    "not_found": "Yeh order nahi mila ji.",
    "not_cancellable": "Yeh order ab cancel nahi ho sakta ji.",
    "sql_blocked": "Maaf kijiye ji, yeh jaankari aapke account ke liye uplabdh nahi hai.",
    "empty_order": "Kaunsa item aur kitna chahiye ji?",
}


@dataclass
class Reply:
    text: str
    source: str          # "llm" | "template"
    grounded: bool       # False only when the LLM draft was rejected
    rejected_numbers: list[str]


def phrase(llm: LLM, intent: str, facts: dict, language: str = "hinglish") -> Reply:
    draft = template(intent, facts)
    # The read-back and the confirmation are what the customer says "haan" to: every line, the
    # total and the day must be there word for word, so they always use the checked template.
    if intent in ("error", "smalltalk", "not_understood", "quote_readback", "order_confirmed"):
        return Reply(draft, "template", True, [])
    out = llm.chat(STYLE, json.dumps({"language": language, "draft": draft, "facts": facts},
                                     ensure_ascii=False, default=str) +
                   "\nRewrite the draft naturally. Return only the reply text.", temperature=0.3)
    if not out:
        return Reply(draft, "template", True, [])
    bad = ungrounded_numbers(out, facts)
    if bad:
        return Reply(draft, "template", False, [str(b) for b in bad])
    return Reply(out.strip(), "llm", True, [])
