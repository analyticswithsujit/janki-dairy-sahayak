"""SQL firewall for text-to-SQL (layer 2 of ADR-0001).

The generated SQL is parsed with sqlglot's Postgres dialect and checked against allowlists, never
regex-matched. The statement that runs is re-generated from the checked AST, so what was checked is
exactly what executes (no parser-differential tricks with comments or odd quoting).
"""
from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.security.auth import Role

# Views each role may query. Base tables are never exposed to the LLM.
ROLE_VIEWS: dict[Role, frozenset[str]] = {
    Role.CUSTOMER: frozenset({"v_catalog", "v_orders", "v_order_items", "v_upcoming_events"}),
    Role.DELIVERY: frozenset({"v_catalog", "v_orders", "v_order_items"}),
    Role.SHOPKEEPER: frozenset({"v_catalog", "v_stock", "v_orders", "v_order_items", "v_customers",
                                "v_daily_sales", "v_upcoming_events"}),
}

# Function node types that are safe (pure, cheap). Everything else, including every unknown
# function (exp.Anonymous: pg_sleep, set_config, dblink, pg_read_file, lo_import ...), is rejected.
ALLOWED_FUNCS = frozenset({
    "And", "Or", "Not", "Xor", "Count", "Sum", "Avg", "Min", "Max", "Round", "Abs", "Ceil", "Floor",
    "Coalesce", "Nullif", "Greatest", "Least", "Case", "If", "Cast", "TryCast", "Lower", "Upper",
    "Length", "Trim", "Concat", "Substring", "Extract", "CurrentDate", "CurrentTimestamp", "TimestampTrunc",
    "DateTrunc", "TimeToStr", "StrToTime", "PercentileCont", "PercentileDisc", "GroupConcat", "ArrayAgg",
    "Stddev", "StddevSamp", "StddevPop", "Variance", "DateAdd", "DateSub", "DateDiff", "Div", "Mod",
    "Pow", "Sqrt", "Ln", "Exp", "Interval",
})
ALLOWED_ANONYMOUS = frozenset({"initcap"})

_FORBIDDEN_NAMES = (
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "Command", "Into", "Lock", "Set",
    "Copy", "Transaction", "Commit", "Rollback", "Use", "Grant", "Revoke", "TruncateTable", "Pragma", "Kill",
    "LoadData", "Analyze", "Describe",
)
# Resolved against the installed sqlglot so a renamed class can never silently disable a check.
FORBIDDEN_NODES = tuple(getattr(exp, n) for n in _FORBIDDEN_NAMES if hasattr(exp, n))


class FirewallError(ValueError):
    pass


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    sql: str | None
    reason: str
    tables: tuple[str, ...] = ()


def check(sql: str, role: Role, max_rows: int = 200) -> Verdict:
    try:
        return Verdict(True, *_check(sql, role, max_rows))
    except FirewallError as e:
        return Verdict(False, None, str(e))


def _check(sql: str, role: Role, max_rows: int) -> tuple[str, str, tuple[str, ...]]:
    if not sql or not sql.strip():
        raise FirewallError("empty query")
    if len(sql) > 4000:
        raise FirewallError("query too long")
    try:
        stmts = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
    except ParseError as e:
        raise FirewallError(f"unparseable: {str(e).splitlines()[0][:120]}") from e
    if len(stmts) != 1:
        raise FirewallError(f"exactly one statement allowed, got {len(stmts)}")
    tree = stmts[0]
    if not isinstance(tree, exp.Select | exp.Union | exp.Intersect | exp.Except):
        raise FirewallError(f"only SELECT is allowed, got {type(tree).__name__}")

    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise FirewallError(f"forbidden clause: {type(node).__name__}")
        if isinstance(node, exp.Anonymous):
            if node.name.lower() not in ALLOWED_ANONYMOUS:
                raise FirewallError(f"function not allowed: {node.name}")
        elif isinstance(node, exp.Func) and type(node).__name__ not in ALLOWED_FUNCS:
            raise FirewallError(f"function not allowed: {type(node).__name__}")

    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    allowed = ROLE_VIEWS[role]
    tables = []
    for t in tree.find_all(exp.Table):
        name = t.name.lower()
        if not name:
            raise FirewallError("table functions are not allowed")
        if t.args.get("db") or t.args.get("catalog"):
            schema = (t.db or "").lower()
            if schema != "public" or t.catalog:
                raise FirewallError(f"schema not allowed: {t.db or t.catalog}")
        if name in cte_names and not t.db:
            continue
        if name not in allowed:
            raise FirewallError(f"relation not allowed for {role.value}: {name}")
        tables.append(name)
    if not tables:
        raise FirewallError("query must read at least one allowed view")

    _enforce_limit(tree, max_rows)
    return tree.sql(dialect="postgres", comments=False), "ok", tuple(sorted(set(tables)))


def _enforce_limit(tree: exp.Expression, max_rows: int) -> None:
    limit = tree.args.get("limit")
    if limit is None:
        tree.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
        return
    val = limit.expression
    if not (isinstance(val, exp.Literal) and val.is_int) or int(val.this) > max_rows:
        tree.set("limit", exp.Limit(expression=exp.Literal.number(max_rows)))
