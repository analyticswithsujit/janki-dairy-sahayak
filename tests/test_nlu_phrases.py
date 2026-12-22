"""Everyday Hindi / Hinglish / English phrasings a customer uses around a read-back.

Found by testing the live demo: "order ghar par deliver kare" right after a read-back was not
understood, while the English version worked because it repeated the product name.
"""
from datetime import date

import pytest

from app.domain.nlu import rule_parse
from scripts.seed_synthetic import PRODUCTS

TODAY = date(2026, 12, 22)
CATALOG = [{"id": i, "sku": p[0], "item": p[1], "name_en": p[2], "name_hi": p[3], "aliases": p[4], "unit": p[5]}
           for i, p in enumerate(PRODUCTS, start=1)]

CASES = [
    # text, intent, fulfilment, days from today
    ("order ghar par deliver kare", "modify_order", "delivery", None),
    ("ghar pe bhej dijiye", "modify_order", "delivery", None),
    ("ghar tak pahucha dena", "modify_order", "delivery", None),
    ("home delivery chahiye", "modify_order", "delivery", None),
    ("delivery kar dijiye", "modify_order", "delivery", None),
    ("मेरे घर पर भेज दीजिए", "modify_order", "delivery", None),
    ("घर पर डिलीवरी कर दो", "modify_order", "delivery", None),
    ("main khud le jaunga", "modify_order", "pickup", None),
    ("dukan se le lenge", "modify_order", "pickup", None),
    ("pickup karenge", "modify_order", "pickup", None),
    ("मैं आकर ले जाऊंगा", "modify_order", "pickup", None),
    ("ghar nahi, khud le jaunga", "modify_order", "pickup", None),
    ("kal bhej dena", "modify_order", "delivery", 1),
    ("parso chahiye", "modify_order", None, 2),
    ("haan ji", "confirm", None, None),
    ("theek hai", "confirm", None, None),
    ("haan kar do", "confirm", None, None),
    ("ji haan pakka", "confirm", None, None),
    ("sahi hai", "confirm", None, None),
    ("order kar do", "confirm", None, None),
    ("हाँ जी ठीक है", "confirm", None, None),
    ("done", "confirm", None, None),
    ("nahi chahiye", "deny", None, None),
    ("rehne do", "deny", None, None),
    ("abhi nahi", "deny", None, None),
    ("नहीं रहने दीजिए", "deny", None, None),
    ("2 kilo ghee ghar pe bhej dijiye", "place_order", "delivery", 0),
    ("ek kilo paneer chahiye", "place_order", None, 0),
    ("kal subah 1 kilo ghee bhijwa dijiye", "place_order", "delivery", 1),
    ("1 kilo ghee, main aakar le jaunga", "place_order", "pickup", 0),
    ("घर पर 2 किलो घी पहुँचा दीजिए", "place_order", "delivery", 0),
    ("mera order kahan hai", "order_status", None, None),
    ("order kab tak aayega", "order_status", None, None),
    ("order cancel kar do", "cancel_order", None, None),
    ("namaste", "smalltalk", None, None),
]


@pytest.mark.parametrize(("text", "intent", "fulfilment", "days"), CASES)
def test_everyday_phrasing(text, intent, fulfilment, days):
    r = rule_parse(text, CATALOG, TODAY)
    assert r.intent == intent
    assert r.fulfilment == fulfilment
    if days is not None:
        assert (r.due_date - TODAY).days == days
