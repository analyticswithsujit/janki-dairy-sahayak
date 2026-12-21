"""First-order onboarding: a new customer gives name, type and full address before anything is quoted.

Why: the shop needs to know who it is cooking for. The address decides whether home delivery is
possible (distance from the shop, `localities` table), the type decides advance rules (event orders
pay an advance), and order history on a known profile is what makes someone a "regular".

It is a small state machine stored on the customer row (`customers.onboarding`), so it works the same
on WhatsApp, in the app and by voice, and survives restarts. The first message (often the order
itself) is kept in `pending_text` and quoted as soon as the details are in, so the customer never has
to repeat it.

    start ─► name ─► segment ─► address ─► [area, if no known area was found] ─► landmark ─► done
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import psycopg

from app.domain.catalog import fold
from app.domain.noshow import NO, YES

DEFAULT_NAMES = {"whatsapp customer", "demo customer", "naya grahak", ""}

SEGMENTS = {
    "home": ("1", "ghar", "home", "family", "parivar", "khud", "apne liye", "घर", "परिवार"),
    "restaurant": ("2", "restaurant", "restraunt", "hotel", "dhaba", "cafe", "caterer", "catering", "mess",
                   "canteen", "dukaan", "shop", "होटल", "ढाबा", "रेस्टोरेंट", "दुकान"),
    "event": ("3", "shaadi", "shadi", "wedding", "party", "event", "function", "tilak", "puja", "bhoj",
              "शादी", "पार्टी", "पूजा", "भोज"),
}
SEGMENT_HI = {"home": "Ghar", "restaurant": "Restaurant / dhaba / hotel", "event": "Shaadi / party / event"}

Q_SEGMENT = ("Order kiske liye hai ji?\n1. Ghar ke liye\n2. Restaurant / dhaba / hotel\n3. Shaadi / party / event\n"
             "Number likhiye (1, 2 ya 3).")
Q_ADDRESS = ("Poora pata likhiye ji: makaan / flat number, gali, mohalla aur area. "
             "Jaise: '12, Gali no. 3, Shivpuri, Boring Road'.")
Q_AREA = "Yeh kaunsa area / mohalla hai ji? Jaise Boring Road, Kankarbagh, Rajendra Nagar, Patna City."
Q_LANDMARK = "Paas mein koi landmark? Jaise mandir, school, bank. Na ho to 'nahi' likhiye."


@dataclass
class Step:
    reply: str
    done: bool = False
    pending_text: str | None = None   # the first message, to be handled as an order once done


def needs_details(conn: psycopg.Connection, customer_id: int) -> bool:
    r = conn.execute("select profile_done_at from customers where id = %s", (customer_id,)).fetchone()
    return r is not None and r["profile_done_at"] is None


def _segment(text: str) -> str | None:
    t = fold(text.lower().strip())
    for seg, words in SEGMENTS.items():
        if any(re.search(rf"(^|\W){re.escape(fold(w))}($|\W)", t) for w in words):
            return seg
    return None


def find_locality(conn: psycopg.Connection, text: str) -> dict | None:
    """Longest alias found in the text wins, so 'Patliputra Colony' beats 'Patliputra'."""
    t = fold(text.lower())
    best, best_len = None, 0
    for row in conn.execute("select name, aliases, distance_km from localities"):
        for a in [row["name"].lower(), *row["aliases"]]:
            fa = fold(a.lower())
            if fa in t and len(fa) > best_len:
                best, best_len = row, len(fa)
    return best


def _clean(text: str, n: int) -> str:
    return re.sub(r"\s+", " ", text).strip()[:n]


def step(conn: psycopg.Connection, customer_id: int, text: str) -> Step:
    c = conn.execute("select id, name, onboarding, pending_text, profile_done_at from customers where id = %s",
                     (customer_id,)).fetchone()
    state, text = c["onboarding"], text.strip()

    def go(next_state: str | None, reply: str, **cols) -> Step:
        sets = ", ".join(f"{k} = %s" for k in cols)
        conn.execute(f"update customers set onboarding = %s{', ' + sets if sets else ''} where id = %s",
                     (next_state, *cols.values(), customer_id))
        return Step(reply)

    if state is None:   # first message from a new customer: keep it, start asking
        known = c["name"].strip().lower() not in DEFAULT_NAMES
        ask = (f"Aapka naam '{c['name']}' hi likhein? Sahi ho to 'haan' likhiye, nahi to apna poora naam likhiye."
               if known else "Aapka poora naam kya hai ji? (Restaurant ho to restaurant ka naam bhi likh sakte hain.)")
        return go("name", "Namaste ji! Janki Ghee Bhandar mein aapka swagat hai 🙏 Pehli baar order ke liye "
                          "bas 3 chhoti baatein chahiye, taaki sahi jagah sahi samay par maal pahunche.\n\n" + ask,
                  pending_text=_clean(text, 500) or None)

    if state == "name":
        if YES.search(text) and c["name"].strip().lower() not in DEFAULT_NAMES:
            return go("segment", f"Dhanyavaad {c['name']} ji. {Q_SEGMENT}")
        name = _clean(text, 80)
        if len(name) < 2 or re.search(r"\d", name):
            return Step("Kripya apna naam likhiye ji, jaise 'Ramesh Kumar'.")
        return go("segment", f"Dhanyavaad {name} ji. {Q_SEGMENT}", name=name)

    if state == "segment":
        seg = _segment(text)
        if seg is None:
            return Step(Q_SEGMENT)
        return go("address", f"Theek hai, {SEGMENT_HI[seg]}. {Q_ADDRESS}", segment=seg)

    if state == "address":
        addr = _clean(text, 300)
        if len(addr) < 8 or not re.search(r"[A-Za-z\u0900-\u097F]{3}", addr):
            return Step("Pata thoda poora likhiye ji. " + Q_ADDRESS)
        loc = find_locality(conn, addr)
        if loc is None:
            return go("area", Q_AREA, address=addr)
        return go("landmark", Q_LANDMARK, address=addr, locality=loc["name"])

    if state == "area":
        loc = find_locality(conn, text)
        area = loc["name"] if loc else _clean(text, 60)
        if len(area) < 3:
            return Step(Q_AREA)
        return go("landmark", Q_LANDMARK, locality=area)

    if state == "landmark":
        landmark = None if NO.search(text) or fold(text.lower()) in ("koi nahi", "कोई नहीं") else _clean(text, 120)
        conn.execute("update customers set landmark = %s, onboarding = null, pending_text = null, "
                     "profile_done_at = now() where id = %s", (landmark, customer_id))
        return Step(summary(conn, customer_id), done=True, pending_text=c["pending_text"])

    raise ValueError(f"unknown onboarding state {state}")


def summary(conn: psycopg.Connection, customer_id: int) -> str:
    p = conn.execute("select * from customer_profile where id = %s", (customer_id,)).fetchone()
    radius = conn.execute("select value #>> '{}' as v from settings where key = 'delivery_radius_km'").fetchone()["v"]
    where = p["address"] + (f" (landmark: {p['landmark']})" if p["landmark"] else "")
    if p["delivers_here"]:
        reach = f"{p['locality']} dukaan se lagbhag {p['distance_km']} km hai, ghar tak delivery ho jaayegi."
    elif p["distance_km"] is not None:
        reach = (f"{p['locality']} dukaan se lagbhag {p['distance_km']} km hai. Home delivery {radius} km tak "
                 f"hoti hai, isliye aapke orders dukaan se pickup honge.")
    else:
        reach = (f"{p['locality']} hamari delivery list mein nahi hai. Abhi pickup rakhenge; delivery ke liye "
                 f"dukaan aapko call karegi.")
    return (f"Shukriya {p['name']} ji, aapki jaankari save ho gayi ✅\nPata: {where}\n{reach}\n"
            f"Pata badalna ho to kabhi bhi 'pata badlo' likhiye.")
