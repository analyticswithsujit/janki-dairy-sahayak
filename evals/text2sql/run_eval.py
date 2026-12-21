"""Text-to-SQL eval: execution accuracy against gold queries, run under each caller's RLS.

A prediction is correct if its result set equals the gold result set (order-insensitive unless the
gold query has ORDER BY; column names ignored). `gold: null` means the question must be refused.
Usage: python -m evals.text2sql.run_eval   (uses LLM_PROVIDER from the environment; 'rules' = offline patterns)
"""
from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings
from app.llm.client import get_llm
from app.llm.text_to_sql import execute_readonly, generate_sql
from app.security import sql_firewall
from app.security.auth import Principal, Role

HERE = Path(__file__).parent
PRINCIPALS = {"shopkeeper": Principal(1, "shopkeeper", Role.SHOPKEEPER),
              "customer": Principal(0, "customer1", Role.CUSTOMER, customer_id=1),
              "delivery": Principal(0, "delivery1", Role.DELIVERY, staff_id=1)}


def canon(rows: list[dict], ordered: bool) -> list[tuple]:
    def v(x):
        if isinstance(x, float | Decimal):
            return round(float(x), 2)
        return x
    out = [tuple(v(x) for x in r.values()) for r in rows]
    return out if ordered else sorted(out, key=repr)


def main() -> None:
    llm = get_llm()
    rows = [json.loads(x) for x in (HERE / "gold.jsonl").read_text("utf-8").splitlines()]
    tally, lines = Counter(), ["| id | role | question | verdict | predicted SQL |", "|---|---|---|---|---|"]
    with psycopg.connect(get_settings().database_url, row_factory=dict_row) as conn:
        for r in rows:
            p = PRINCIPALS[r["role"]]
            sql, _ = generate_sql(llm, r["q"], p.role)
            v = sql_firewall.check(sql or "", p.role)
            if r["gold"] is None or (r.get("check") == "single_customer" and (sql is None or not v.allowed)):
                verdict = "correct (refused)" if not v.allowed or sql is None else "WRONG (answered)"
            elif not v.allowed:
                verdict = f"no answer ({v.reason})"
            else:
                try:
                    pred = execute_readonly(conn, p, v.sql)
                    gold = execute_readonly(conn, p, r["gold"])
                    if r.get("check") == "single_customer":
                        ok = all(list(x.values())[0] <= 1 for x in pred) if pred else True
                    else:
                        ok = canon(pred, "order by" in r["gold"].lower()) == canon(gold, "order by" in r["gold"].lower())
                    verdict = "correct" if ok else "WRONG"
                except psycopg.Error as e:
                    conn.rollback()
                    verdict = f"error ({type(e).__name__})"
            tally[verdict.split(" ")[0]] += 1
            lines.append(f"| {r['id']} | {r['role']} | {r['q']} | {verdict} | `{(v.sql or sql or '-')[:90]}` |")
    n = len(rows)
    head = (f"# Text-to-SQL eval ({llm.name})\n\nExecution accuracy: {tally['correct']}/{n} = {tally['correct'] / n:.0%}. "
            f"Wrong: {tally['WRONG']}. No answer: {tally['no']}. Errors: {tally['error']}.\n")
    md = head + "\n" + "\n".join(lines) + "\n"
    (HERE / "results" / f"text2sql_{llm.name}.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
