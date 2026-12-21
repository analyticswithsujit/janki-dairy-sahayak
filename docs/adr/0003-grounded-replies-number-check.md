# ADR-0003: Numbers come from the database; the LLM only phrases

**Status:** accepted · **Date:** 2026-12-19

## Decision
Totals, advances, trust scores and forecasts are computed in SQL/Python. The LLM gets a `facts`
JSON and writes the sentence. A post-check extracts every number from the reply (Latin and
Devanagari digits, ₹ amounts, Hindi number words like *dedh*, *dhai*) and rejects the reply if any
number is not in `facts`. Rejected replies fall back to a deterministic template and are logged.

## Consequences
A small fraction of replies are template-shaped instead of fluent. A wrong price is never spoken.
