"""On perfect transcripts the NLU must get every order entity right (the STT eval's upper bound)."""
import json
from decimal import Decimal
from pathlib import Path

import pytest

from evals.stt.run_eval import entities, norm

ROWS = [json.loads(x) for x in (Path(__file__).parents[1] / "evals/stt/dataset.jsonl").read_text("utf-8").splitlines()]


@pytest.mark.parametrize("row", [r for r in ROWS if r["expected"]], ids=lambda r: r["id"])
def test_nlu_on_reference_transcripts(row):
    exp = {(s, Decimal(str(q)).normalize()) for s, q in row["expected"]}
    assert entities(row["ref"]) == exp
    if row.get("alt_ref"):
        assert entities(row["alt_ref"]) == exp


def test_norm_unifies_digits_and_punctuation():
    assert norm("२ किलो, घी!") == "2 किलो घी"
    assert norm("1.5 kg.") == "1.5 kg"
