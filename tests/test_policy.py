from decimal import Decimal

import pytest

from app.domain.money import fmt_qty, rupees
from app.domain.policy import Line, PolicySettings, decide_advance, trust_score

S = PolicySettings(Decimal(5), Decimal(30), 10, 0.6, 0.9, 10)


def L(qty, cap=None, sku="PANEER-FRESH"):
    return Line(sku, Decimal(str(qty)), Decimal(cap) if cap else None)


def test_exactly_threshold_needs_no_advance():
    d = decide_advance([L(5)], 210000, False, 0, 0, S)
    assert d.required_paise == 0 and not d.is_bulk


def test_above_threshold_needs_advance_rounded_up_to_10_rupees():
    d = decide_advance([L("5.25")], 220500, False, 0, 0, S)
    assert d.is_bulk and d.reasons == ["bulk:PANEER-FRESH"]
    assert d.required_paise == 67000  # 30% of ₹2,205 = ₹661.50 -> ₹670


def test_per_product_cap_overrides_kg_threshold():
    assert decide_advance([L(30, cap=30, sku="BREAD-WHITE")], 135000, False, 0, 0, S).required_paise == 0
    assert decide_advance([L(31, cap=30, sku="BREAD-WHITE")], 139500, False, 0, 0, S).is_bulk


def test_event_order_always_needs_advance_even_for_regulars():
    d = decide_advance([L(2)], 84000, True, 50, 0, S)
    assert d.reasons == ["event"] and d.required_paise == 26000


def test_low_trust_customer_pays_advance_on_small_order():
    assert trust_score(0, 2) < 0.6
    d = decide_advance([L(1)], 42000, False, 0, 2, S)
    assert d.reasons == ["low_trust"] and d.required_paise == 13000


def test_trusted_regular_gets_bulk_advance_waived():
    d = decide_advance([L(8)], 336000, False, 40, 0, S)
    assert d.required_paise == 0 and d.is_bulk and d.reasons == ["waived_regular"]


def test_regular_without_enough_history_still_pays():
    assert decide_advance([L(8)], 336000, False, 9, 0, S).required_paise > 0


@pytest.mark.parametrize("f,n,expected", [(0, 0, 0.8), (10, 0, 0.933), (10, 3, 0.667), (0, 1, 0.571)])
def test_trust_score(f, n, expected):
    assert trust_score(f, n) == expected


def test_rupee_formatting_uses_indian_grouping():
    assert rupees(206000) == "₹2,060"
    assert rupees(12345678) == "₹1,23,456.78"
    assert rupees(5000) == "₹50"
    assert fmt_qty(Decimal("2.50"), "kg") == "2.5 kg"
    assert fmt_qty(Decimal("1"), "packet") == "1 packet"
