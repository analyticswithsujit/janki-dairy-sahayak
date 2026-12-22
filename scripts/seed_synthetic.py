"""Deterministic synthetic data for Janki Ghee Bhandar.

Everything here is made up: names, phones, restaurants and sales. Demand follows the festival and
wedding calendar already in the database (effective_lift, season_lift), a weekday pattern, a mild
growth trend and noise, so the forecasting module has realistic structure to learn.

Usage: python -m scripts.seed_synthetic [--start 2025-01-01] [--today 2026-12-19] [--seed 42]
"""
from __future__ import annotations

import argparse
import math
import random
from dataclasses import dataclass
from datetime import date, timedelta

import bcrypt
import psycopg

from app.config import get_settings
from app.timeutil import shop_today

# sku, item, name_en, name_hi, aliases, unit, price (paise), stock, no_advance_max_qty, min, step, share
PRODUCTS = [
    ("GHEE-DESI", "ghee", "Desi cow ghee", "देसी गाय का घी",
     ["ghee", "ghi", "desi ghee", "cow ghee", "gaay ka ghee", "घी", "देसी घी"], "kg", 78000, 60, None, 0.25, 0.25, 0.65),
    ("GHEE-BHAINS", "ghee", "Buffalo ghee", "भैंस का घी",
     ["bhains ka ghee", "buffalo ghee", "भैंस घी", "बफेलो घी", "बफलो घी"], "kg", 68000, 40, None, 0.25, 0.25, 0.35),
    ("MAKHAN-WHITE", "makhan", "White makhan (fresh)", "सफ़ेद मक्खन",
     ["makhan", "makkhan", "white butter", "safed makhan", "मक्खन", "माखन", "वाइट बटर", "व्हाइट बटर"],
     "kg", 56000, 25, None, 0.25, 0.25, 1.0),
    ("BUTTER-SALTED", "butter", "Salted table butter", "नमकीन बटर",
     ["butter", "batar", "salted butter", "table butter", "बटर"], "kg", 54000, 30, None, 0.1, 0.1, 1.0),
    ("PANEER-FRESH", "paneer", "Fresh paneer", "ताज़ा पनीर",
     ["paneer", "panir", "fresh paneer", "पनीर"], "kg", 42000, 80, None, 0.25, 0.25, 0.75),
    ("PANEER-MALAI", "paneer", "Malai paneer", "मलाई पनीर",
     ["malai paneer", "soft paneer", "मलाई पनीर"], "kg", 46000, 30, None, 0.25, 0.25, 0.25),
    ("BREAD-WHITE", "bread", "White bread (400 g)", "सफ़ेद ब्रेड",
     ["bread", "white bread", "double roti", "pav roti", "ब्रेड", "डबल रोटी"], "packet", 4500, 120, 30, 1, 1, 0.7),
    ("BREAD-BROWN", "bread", "Brown bread (400 g)", "ब्राउन ब्रेड",
     ["brown bread", "atta bread", "ब्राउन ब्रेड"], "packet", 5500, 60, 30, 1, 1, 0.3),
]

# Typical walk-in units per day on a normal weekday (kg, or packets for bread)
BASE_DAILY = {"ghee": 6.0, "paneer": 9.0, "butter": 3.0, "makhan": 2.5, "bread": 38.0}
WEEKDAY = [0.95, 0.92, 0.95, 0.97, 1.02, 1.12, 1.22]  # Mon..Sun

FIRST = ["Ramesh", "Sunita", "Anil", "Kiran", "Rajesh", "Pooja", "Manoj", "Rekha", "Vinod", "Anita",
         "Sanjay", "Priya", "Ashok", "Neha", "Dinesh", "Kavita", "Pankaj", "Seema", "Rakesh", "Mamta",
         "Arvind", "Nisha", "Mukesh", "Shalini", "Santosh", "Ritu", "Alok", "Geeta", "Ranjit", "Usha",
         "Imran", "Farzana", "Salman", "Nazia", "Harpreet", "Gurpreet", "Joseph", "Mary"]
LAST = ["Kumar", "Singh", "Prasad", "Sinha", "Yadav", "Jha", "Mishra", "Sharma", "Gupta", "Choudhary",
        "Verma", "Pandey", "Thakur", "Ansari", "Khan", "Kaur", "Rai", "Srivastava"]
# Surnames that go naturally with each first name. Bihar usage: women are often "Devi" or "Kumari";
# Muslim, Sikh and Christian names keep their own surnames. A random LAST draw is mapped into the
# matching group, so the random stream (and every number downstream) is unchanged.
_HINDU_M = ["Kumar", "Singh", "Prasad", "Sinha", "Yadav", "Jha", "Mishra", "Sharma", "Gupta", "Choudhary",
            "Verma", "Pandey", "Thakur", "Rai", "Srivastava"]
_HINDU_F = ["Devi", "Kumari", "Sinha", "Singh", "Yadav", "Jha", "Mishra", "Sharma", "Gupta", "Verma", "Pandey",
            "Srivastava"]
SURNAMES = {
    **{n: _HINDU_M for n in ["Ramesh", "Anil", "Rajesh", "Manoj", "Vinod", "Sanjay", "Ashok", "Dinesh", "Pankaj",
                             "Rakesh", "Arvind", "Mukesh", "Santosh", "Alok", "Ranjit"]},
    **{n: _HINDU_F for n in ["Sunita", "Kiran", "Pooja", "Rekha", "Anita", "Priya", "Neha", "Kavita", "Seema",
                             "Mamta", "Nisha", "Shalini", "Ritu", "Geeta", "Usha"]},
    "Imran": ["Ansari", "Khan", "Siddiqui", "Alam"], "Salman": ["Ansari", "Khan", "Siddiqui", "Alam"],
    "Farzana": ["Khatoon", "Parveen", "Ansari", "Khan"], "Nazia": ["Khatoon", "Parveen", "Ansari", "Khan"],
    "Harpreet": ["Kaur"], "Gurpreet": ["Singh"], "Joseph": ["Thomas", "Francis", "Masih"],
    "Mary": ["Thomas", "Francis", "Masih"],
}


def natural_name(first: str, last: str) -> str:
    """Pair a first name with a surname that fits it; keeps `last` when it already fits."""
    group = SURNAMES.get(first)
    if not group or last in group:
        return f"{first} {last}"
    return f"{first} {group[LAST.index(last) % len(group)] if last in LAST else group[0]}"


LOCALITIES = ["Kankarbagh", "Boring Road", "Rajendra Nagar", "Patliputra Colony", "Bailey Road", "Danapur",
              "Kidwaipuri", "Ashok Rajpath", "Anisabad", "Bahadurpur", "Gardanibagh", "Patna City",
              "Kurji", "Fraser Road", "Saguna More"]
LANES = ["Gali no. 2", "Gali no. 5", "Shivpuri", "Nehru Nagar", "Mahesh Nagar", "Road no. 4", "Pathak Tola",
         "Krishna Apartment, Flat 3B", "Sai Enclave, Flat 204", "Lohanipur", "Chitragupta Nagar"]
LANDMARKS = [None, "Hanuman mandir ke paas", "Sabji mandi ke saamne", "SBI ATM ke bagal mein", "Govt school ke peeche",
             "Durga mandir gali", "Patanjali store ke upar", None]
RESTAURANTS = ["Maurya Rasoi", "Ganga Tat Dhaba", "Bhojpuri Zaika", "Litti Junction", "Pataliputra Thali House",
               "Sonpur Sweets & Snacks", "Gandhi Maidan Cafe", "Rajgir Rasoi", "Mithila Bhojanalaya",
               "Golghar Paneer Corner", "Champaran Kitchen", "Kosi Family Restaurant", "Nalanda Veg Point",
               "Buddha Marg Biryani", "Bihari Swaad", "Sabzi Bagh Chaat", "Patna Sahib Langar Supplies",
               "Ashiana Caterers", "Shubh Vivah Caterers", "Anand Bhoj Caterers"]


@dataclass
class Cust:
    id: int
    segment: str
    reliability: float  # hidden true probability of showing up


def _round_step(x: float, step: float) -> float:
    return max(step, round(round(x / step) * step, 3))


def _rupee_round_up(paise: int, rupees: int) -> int:
    unit = rupees * 100
    return int(math.ceil(paise / unit) * unit)


def seed(conn: psycopg.Connection, start: date, today: date, rng_seed: int = 42) -> dict[str, int]:
    rng = random.Random(rng_seed)
    addr_rng = random.Random(rng_seed + 1)
    cur = conn.cursor()

    # Products ----------------------------------------------------------------
    prod_ids: dict[str, int] = {}
    for sku, item, en, hi, aliases, unit, price, stock, nam, mn, step, _ in PRODUCTS:
        prod_ids[sku] = cur.execute(
            """insert into products (sku, item, name_en, name_hi, aliases, unit, price_paise, stock_qty,
                 no_advance_max_qty, min_qty, qty_step, image_url)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
            (sku, item, en, hi, aliases, unit, price, stock, nam, mn, step, f"/static/img/{sku.lower()}.webp"),
        ).fetchone()[0]
    prices = {sku: p[6] for sku, p in zip(prod_ids, PRODUCTS, strict=True)}
    by_item: dict[str, list[tuple[str, float]]] = {}
    for p in PRODUCTS:
        by_item.setdefault(p[1], []).append((p[0], p[11]))

    # Customers -----------------------------------------------------------------
    custs: list[Cust] = []
    used_phones: set[str] = set()

    def phone() -> str:
        while True:
            ph = f"+919{rng.randint(100000000, 999999999)}"
            if ph not in used_phones:
                used_phones.add(ph)
                return ph

    def add_customer(name: str, segment: str, reliability: float) -> None:
        ph, loc, lang = phone(), rng.choice(LOCALITIES), rng.choice(["hi", "hi", "hinglish", "en"])
        # Addresses use their own RNG so the main stream (and so every sales number and backtest result)
        # is unchanged by adding them.
        if segment != "restaurant":   # homes and event families
            addr = f"{addr_rng.randint(1, 240)}, {addr_rng.choice(LANES)}, {loc}"
        else:
            addr = f"{name}, {addr_rng.choice(['Main Road', 'Chowk', 'Market'])}, {loc}"
        cid = cur.execute(
            "insert into customers (name, phone, segment, locality, address, landmark, language) "
            "values (%s,%s,%s,%s,%s,%s,%s) returning id",
            (name, ph, segment, loc, addr, addr_rng.choice(LANDMARKS), lang),
        ).fetchone()[0]
        custs.append(Cust(cid, segment, reliability))

    for _ in range(90):
        add_customer(natural_name(rng.choice(FIRST), rng.choice(LAST)), "home", rng.choice([0.99, 0.98, 0.97, 0.9, 0.75]))
    for name in RESTAURANTS[:15]:
        add_customer(name, "restaurant", rng.choice([0.995, 0.99, 0.98, 0.93]))
    for name in RESTAURANTS[15:]:
        add_customer(name, "event", rng.choice([0.97, 0.92, 0.85]))
    for _ in range(25):  # families booking for a wedding or party
        add_customer(f"{natural_name(rng.choice(FIRST), rng.choice(LAST))} (family event)", "event", rng.choice([0.95, 0.9, 0.8]))

    homes = [c for c in custs if c.segment == "home"]
    restaurants = [c for c in custs if c.segment == "restaurant"]
    events_c = [c for c in custs if c.segment == "event"]

    # Users ---------------------------------------------------------------------
    def pw(p: str) -> str:
        return bcrypt.hashpw(p.encode(), bcrypt.gensalt(rounds=10)).decode()

    cur.execute("insert into app_users (username, password_hash, role, display_name) values (%s,%s,'shopkeeper',%s)",
                ("shopkeeper", pw("janki@demo"), "Janki Ghee Bhandar (owner)"))
    staff_ids = []
    for i, nm in enumerate(["Raju", "Bablu"], start=1):
        uid = cur.execute(
            "insert into app_users (username, password_hash, role, display_name) values (%s,%s,'delivery',%s) returning id",
            (f"delivery{i}", pw("delivery@demo"), nm)).fetchone()[0]
        staff_ids.append(cur.execute(
            "insert into delivery_staff (user_id, name, phone) values (%s,%s,%s) returning id",
            (uid, nm, phone())).fetchone()[0])
    demo_customers = [homes[0], homes[1], restaurants[0], events_c[0]]
    for i, c in enumerate(demo_customers, start=1):
        name = cur.execute("select name from customers where id=%s", (c.id,)).fetchone()[0]
        cur.execute("insert into app_users (username, password_hash, role, customer_id, display_name) "
                    "values (%s,%s,'customer',%s,%s)", (f"customer{i}", pw("customer@demo"), c.id, name))
    demo_customers[0].reliability = 0.99

    # Calendar lifts from the database (single source of truth) ---------------------
    lift: dict[tuple[date, str], float] = {}
    for d, item, ev in cur.execute("select date, item, event_lift from effective_lift"):
        lift[(d, item)] = float(ev)
    for d, item, sl in cur.execute("select date, item, season_lift from season_lift"):
        lift[(d, item)] = lift.get((d, item), 1.0) * float(sl)
    wedding_days = {r[0] for r in cur.execute("select date from events where event_key = 'wedding_muhurat'")}

    # Walk-in sales -----------------------------------------------------------------
    walk_rows = []
    d = start
    while d < today:
        years = (d - start).days / 365.0
        for item, base in BASE_DAILY.items():
            mu = base * WEEKDAY[d.weekday()] * (1 + 0.08 * years) * lift.get((d, item), 1.0)
            qty_total = mu * math.exp(rng.gauss(0, 0.18) - 0.0162)
            for sku, share in by_item[item]:
                step = 1.0 if item == "bread" else 0.25
                q = _round_step(qty_total * share, step)
                walk_rows.append((d, prod_ids[sku], q))
        d += timedelta(days=1)
    with cur.copy("copy walk_in_sales (sale_date, product_id, qty) from stdin") as cp:
        for r in walk_rows:
            cp.write_row(r)

    # Orders --------------------------------------------------------------------------
    settings = {k: v for k, v in cur.execute("select key, value from settings")}
    max_kg = float(settings["no_advance_max_kg"])
    adv_pct = float(settings["advance_pct"])
    stats = {c.id: [0, 0] for c in custs}  # fulfilled, no_show (for live trust while generating)
    n_orders = 0

    def trust(cid: int) -> float:
        f, n = stats[cid]
        return (f + 4) / (f + 2 * n + 5)

    def create_order(c: Cust, due: date, lines: list[tuple[str, float]], is_event: bool,
                     fulfilment: str, channel: str) -> None:
        nonlocal n_orders
        line_rows = []
        total = 0
        is_bulk = False
        for sku, q in lines:
            limit = PRODUCTS[[p[0] for p in PRODUCTS].index(sku)][8] or max_kg
            is_bulk |= q > limit
            lt = int(round(prices[sku] * q))
            total += lt
            line_rows.append((prod_ids[sku], q, prices[sku], lt))
        f_cnt = stats[c.id][0]
        waive = (not is_event and trust(c.id) >= float(settings["trust_waive_advance"])
                 and f_cnt >= int(settings["trust_waive_min_orders"]))
        needs_adv = (is_bulk or is_event or trust(c.id) < float(settings["trust_min_no_advance"])) and not waive
        adv = _rupee_round_up(int(total * adv_pct / 100), int(settings["advance_round_to_rupees"])) if needs_adv else 0
        lead = rng.randint(4, 25) if is_event else (rng.randint(1, 6) if is_bulk else rng.randint(0, 2))
        created = due - timedelta(days=lead)
        paid = adv if (adv and rng.random() < 0.9) else 0

        if due < today:
            p_show = c.reliability if not paid else 0.5 + c.reliability / 2
            r = rng.random()
            if r < 0.02:
                status = "cancelled"
            elif r < 0.02 + (1 - p_show):
                status = "no_show"
                stats[c.id][1] += 1
            else:
                status = "fulfilled"
                stats[c.id][0] += 1
            confirmed = True
        else:
            status = rng.choice(["placed", "placed", "confirmed"])
            confirmed = status == "confirmed"
        oid = cur.execute(
            """insert into orders (customer_id, status, channel, fulfilment, due_date, is_bulk, is_event,
                 total_paise, advance_required_paise, advance_paid_paise, customer_confirmed_at,
                 delivery_staff_id, created_at, updated_at)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
            (c.id, status, channel, fulfilment, due, is_bulk, is_event, total, adv, paid,
             f"{created + timedelta(days=max(0, lead - 1))} 19:00+05:30" if confirmed and (is_bulk or is_event) else None,
             rng.choice(staff_ids) if fulfilment == "delivery" else None,
             f"{created} {rng.randint(8, 20):02d}:{rng.randint(0, 59):02d}:00+05:30",
             f"{min(due, today)} 20:00:00+05:30"),
        ).fetchone()[0]
        cur.executemany("insert into order_items (order_id, product_id, qty, unit_price_paise, line_total_paise) "
                        "values (%s,%s,%s,%s,%s)", [(oid, *lr) for lr in line_rows])
        n_orders += 1

    end = today + timedelta(days=21)
    d = start
    weekly_rest = {c.id: rng.sample(range(7), k=rng.choice([2, 3])) for c in restaurants}
    while d < end:
        # Home orders: small, mostly delivery
        for _ in range(_poisson(rng, 2.2 * lift.get((d, "ghee"), 1.0) ** 0.5)):
            c = rng.choice(homes)
            item = rng.choices(["ghee", "paneer", "butter", "makhan", "bread"], weights=[3, 4, 2, 2, 2])[0]
            sku = rng.choices([s for s, _ in by_item[item]], weights=[w for _, w in by_item[item]])[0]
            q = rng.choice([1, 2, 3]) if item == "bread" else rng.choice([0.5, 1, 1, 2, 3])
            create_order(c, d, [(sku, float(q))], False, rng.choice(["delivery", "pickup"]),
                         rng.choice(["voice", "chat", "whatsapp", "phone"]))
        # Restaurants: regular weekly paneer / butter, sometimes above 5 kg
        for c in restaurants:
            if d.weekday() in weekly_rest[c.id]:
                lines = [("PANEER-FRESH", _round_step(rng.uniform(3, 9) * lift.get((d, "paneer"), 1.0) ** 0.5, 0.5)),
                         ("BUTTER-SALTED", _round_step(rng.uniform(1, 3), 0.5))]
                if rng.random() < 0.3:
                    lines.append(("GHEE-DESI", _round_step(rng.uniform(1, 4), 0.5)))
                create_order(c, d, lines, False, "delivery", rng.choice(["whatsapp", "phone", "voice"]))
        # Event orders cluster on wedding days and big festivals
        n_ev = _poisson(rng, 1.6 if d in wedding_days else 0.08 * lift.get((d, "paneer"), 1.0))
        for _ in range(n_ev):
            c = rng.choice(events_c)
            lines = [("PANEER-FRESH", float(rng.choice([10, 15, 20, 25, 30, 40]))),
                     ("GHEE-DESI", float(rng.choice([5, 8, 10, 15])))]
            if rng.random() < 0.5:
                lines.append(("MAKHAN-WHITE", float(rng.choice([2, 3, 5, 8]))))
            create_order(c, d, lines, True, rng.choice(["delivery", "pickup"]), rng.choice(["phone", "voice", "whatsapp"]))
        d += timedelta(days=1)

    # Demo cases for the no-show engine: unconfirmed bulk/event orders due tomorrow
    tomorrow = today + timedelta(days=1)
    create_order(events_c[0], tomorrow, [("PANEER-FRESH", 25.0), ("GHEE-DESI", 8.0)], True, "pickup", "voice")
    create_order(homes[3], tomorrow, [("GHEE-DESI", 6.0)], False, "pickup", "voice")
    cur.execute("update orders set status='placed', customer_confirmed_at=null where due_date = %s "
                "and (is_bulk or is_event)", (tomorrow,))

    for cid, (f, n) in stats.items():
        cur.execute("update customers set fulfilled_count=%s, no_show_count=%s where id=%s", (f, n, cid))
    return {"products": len(PRODUCTS), "customers": len(custs), "walk_in_rows": len(walk_rows), "orders": n_orders}


def _poisson(rng: random.Random, lam: float) -> int:
    lim, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= lim:
            return k
        k += 1



FIX_NAMES_MARK = "data:demo_names_v2"


def fix_demo_names(conn: psycopg.Connection) -> int:
    """Once per database: re-pair seeded names made before natural_name() existed ("Rekha Kumar")."""
    done = conn.execute("select 1 from schema_migrations where version = %s", (FIX_NAMES_MARK,)).fetchone()
    if done:
        return 0
    changed = 0
    for cid, name in conn.execute("select id, name from customers order by id").fetchall():
        base, suffix = (name[:-len(" (family event)")], " (family event)") if name.endswith(" (family event)") \
            else (name, "")
        parts = base.split(" ")
        if len(parts) != 2 or parts[0] not in SURNAMES or parts[1] not in LAST:
            continue
        new = natural_name(*parts) + suffix
        if new != name:
            conn.execute("update customers set name = %s where id = %s", (new, cid))
            conn.execute("update app_users set display_name = %s where customer_id = %s", (new, cid))
            changed += 1
    conn.execute("insert into schema_migrations (version) values (%s)", (FIX_NAMES_MARK,))
    conn.commit()
    return changed

def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--start", type=date.fromisoformat, default=date(2025, 1, 1))
    p.add_argument("--today", type=date.fromisoformat, default=shop_today())
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()
    with psycopg.connect(get_settings().database_owner_url) as conn:
        print(seed(conn, args.start, args.today, args.seed))


if __name__ == "__main__":
    main()
