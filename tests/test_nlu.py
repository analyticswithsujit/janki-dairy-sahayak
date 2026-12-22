from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.domain.nlu import parse_date, rule_parse
from scripts.seed_synthetic import PRODUCTS

TODAY = date(2026, 12, 19)
CATALOG = [{"id": i, "sku": p[0], "item": p[1], "name_en": p[2], "name_hi": p[3], "aliases": p[4], "unit": p[5]}
           for i, p in enumerate(PRODUCTS, start=1)]


def lines(text):
    r = rule_parse(text, CATALOG, TODAY)
    return r.intent, [(ln.product, ln.qty) for ln in r.lines], r


@pytest.mark.parametrize("text,expected", [
    ("2 kilo ghee", [("GHEE-DESI", Decimal(2))]),
    ("do kilo paneer aur ek kilo makhan", [("PANEER-FRESH", Decimal(2)), ("MAKHAN-WHITE", Decimal(1))]),
    ("dhai kilo malai paneer", [("PANEER-MALAI", Decimal("2.5"))]),
    ("500 gram butter", [("BUTTER-SALTED", Decimal("0.5"))]),
    ("aadha kilo bhains ka ghee", [("GHEE-BHAINS", Decimal("0.5"))]),
    ("मुझे २ किलो घी चाहिए", [("GHEE-DESI", Decimal(2))]),
    ("दो किलो पनीर", [("PANEER-FRESH", Decimal(2))]),
    ("3 packet bread", [("BREAD-WHITE", Decimal(3))]),
    ("ghee de do", [("GHEE-DESI", Decimal(1))]),              # "do" is a verb here, not 2
    ("मुझे तो किलो गी चाही", [("GHEE-DESI", Decimal(2))]),     # real Whisper-small output for "दो किलो घी"
    ("मुझे तो घी चाहिए", [("GHEE-DESI", Decimal(1))]),         # "तो" without a unit is not a number
    ("डेड किलो बैंस का गी", [("GHEE-BHAINS", Decimal("1.5"))]),
    ("sawa kilo paneer", [("PANEER-FRESH", Decimal("1.25"))]),
    ("I need 1.5 kg paneer and 2 kg desi ghee", [("PANEER-FRESH", Decimal("1.5")), ("GHEE-DESI", Decimal(2))]),
])
def test_order_lines(text, expected):
    intent, got, _ = lines(text)
    assert intent == "place_order"
    assert got == expected


def test_date_and_delivery_slots():
    _, _, r = lines("kal ke liye 2 kilo paneer ghar bhej dena")
    assert r.due_date == TODAY + timedelta(days=1) and r.fulfilment == "delivery"
    assert parse_date("parson", TODAY) == TODAY + timedelta(days=2)
    assert parse_date("25 tarikh ko", TODAY) == date(2026, 12, 25)
    assert parse_date("5 tarikh", TODAY) == date(2027, 1, 5)


@pytest.mark.parametrize("text,intent", [
    ("haan", "confirm"), ("haan ji pakka", "confirm"), ("हाँ", "confirm"), ("nahi", "deny"),
    ("mera order kahan hai", "order_status"), ("order 42 cancel karo", "cancel_order"),
    ("aaj kitne order pending hain?", "ask_data"), ("pichhle hafte kitna ghee bika", "ask_data"),
    ("namaste", "smalltalk"),
])
def test_intents(text, intent):
    assert rule_parse(text, CATALOG, TODAY).intent == intent


def test_seeded_names_pair_naturally():
    from scripts.seed_synthetic import natural_name
    assert natural_name("Rekha", "Kumar") == "Rekha Devi"
    assert natural_name("Ramesh", "Kumar") == "Ramesh Kumar"
    assert natural_name("Imran", "Kaur").split()[1] in {"Ansari", "Khan", "Siddiqui", "Alam"}
    assert natural_name("Harpreet", "Singh") == "Harpreet Kaur"
