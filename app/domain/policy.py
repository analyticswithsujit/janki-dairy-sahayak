"""Advance-payment policy and trust score. Pure functions: no I/O, fully unit-tested."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal


def trust_score(fulfilled: int, no_shows: int) -> float:
    """Beta-smoothed reliability. Mirrors the SQL function trust_score() in 001_core.sql."""
    return round((fulfilled + 4) / (fulfilled + 2 * no_shows + 5), 3)


@dataclass(frozen=True)
class PolicySettings:
    no_advance_max_kg: Decimal
    advance_pct: Decimal
    advance_round_to_rupees: int
    trust_min_no_advance: float
    trust_waive_advance: float
    trust_waive_min_orders: int

    @classmethod
    def from_rows(cls, rows: dict) -> PolicySettings:
        return cls(Decimal(str(rows["no_advance_max_kg"])), Decimal(str(rows["advance_pct"])),
                   int(rows["advance_round_to_rupees"]), float(rows["trust_min_no_advance"]),
                   float(rows["trust_waive_advance"]), int(rows["trust_waive_min_orders"]))


@dataclass(frozen=True)
class Line:
    sku: str
    qty: Decimal
    no_advance_max_qty: Decimal | None  # per-product override (e.g. 30 packets of bread)


@dataclass
class AdvanceDecision:
    required_paise: int
    is_bulk: bool
    reasons: list[str] = field(default_factory=list)  # machine-readable codes, rendered by templates


def decide_advance(lines: list[Line], total_paise: int, is_event: bool, fulfilled: int, no_shows: int,
                   s: PolicySettings) -> AdvanceDecision:
    reasons: list[str] = []
    bulk_skus = [ln.sku for ln in lines if ln.qty > (ln.no_advance_max_qty or s.no_advance_max_kg)]
    is_bulk = bool(bulk_skus)
    trust = trust_score(fulfilled, no_shows)
    if is_bulk:
        reasons.append("bulk:" + ",".join(bulk_skus))
    if is_event:
        reasons.append("event")
    if trust < s.trust_min_no_advance:
        reasons.append("low_trust")
    if (is_bulk and not is_event and "low_trust" not in reasons
            and trust >= s.trust_waive_advance and fulfilled >= s.trust_waive_min_orders):
        reasons = ["waived_regular"]
    if not reasons or reasons == ["waived_regular"]:
        return AdvanceDecision(0, is_bulk, reasons)
    raw = total_paise * s.advance_pct / 100
    unit = s.advance_round_to_rupees * 100
    amount = int(math.ceil(raw / unit) * unit)
    return AdvanceDecision(min(amount, total_paise), is_bulk, reasons)
