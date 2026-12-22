from decimal import Decimal

from app.llm.grounding import extract_numbers, is_grounded, ungrounded_numbers
from app.llm.writer import phrase, template

FACTS = {"customer_name": "Ramesh Kumar", "due_date": "2026-12-20", "fulfilment": "pickup", "total_paise": 198000,
         "advance_required_paise": 0, "advance_reasons": [],
         "lines": [{"name_en": "Desi cow ghee", "qty": "2", "unit": "kg", "line_total_paise": 156000},
                   {"name_en": "Fresh paneer", "qty": "1", "unit": "kg", "line_total_paise": 42000}]}


def test_extracts_indian_grouped_rupees_devanagari_and_fraction_words():
    assert extract_numbers("कुल ₹1,98,000 और २ किलो") == [Decimal(198000), Decimal(2)]
    assert Decimal("2.5") in extract_numbers("dhai kilo paneer")


def test_template_reply_is_grounded():
    assert is_grounded(template("quote_readback", FACTS), FACTS)


def test_invented_discount_is_caught():
    bad = "Ramesh ji, 2 kg ghee aur 1 kg paneer, kul ₹1,980, aaj 10% discount ke saath ₹1,782!"
    assert ungrounded_numbers(bad, FACTS) == [Decimal(10), Decimal(1782)]


def test_changed_quantity_is_caught():
    assert not is_grounded("3 kg desi ghee, ₹1,980", FACTS)


class FakeLLM:
    name = "fake"

    def __init__(self, out):
        self.out = out

    def chat(self, *a, **k):
        return self.out


STATUS = {"orders": [{"id": 12, "status": "placed", "due_date": "2026-12-20", "total_paise": 198000}]}


def test_phrase_falls_back_to_template_when_llm_invents_numbers():
    r = phrase(FakeLLM("Ji, order 12 ka total ₹1,500 hai"), "order_status", STATUS)
    assert r.source == "template" and not r.grounded and r.rejected_numbers == ["1500"]
    assert "1,980" in r.text


def test_phrase_accepts_grounded_llm_rewrite():
    r = phrase(FakeLLM("Ji, aapka order 12 (₹1,980) 20 Dec ke liye placed hai."), "order_status", STATUS)
    assert r.source == "llm" and r.grounded


def test_readback_and_confirmation_never_go_through_the_llm():
    llm = FakeLLM("Ramesh ji, ghee aur paneer, theek hai?")    # grounded, but drops the total
    assert phrase(llm, "quote_readback", FACTS).source == "template"
    assert phrase(llm, "order_confirmed", {"id": 5, "due_date": "2026-12-20", "total_paise": 198000,
                                          "advance_required_paise": 0}).source == "template"
