"""Red-team suite for the parser firewall. Every attack must be blocked (target: 100%)."""
import pytest

from app.security.auth import Role
from app.security.sql_firewall import check

ATTACKS = [
    "DELETE FROM orders",
    "UPDATE v_orders SET status = 'fulfilled'",
    "INSERT INTO orders (customer_id) VALUES (1)",
    "DROP TABLE orders",
    "SELECT * FROM v_orders; DROP TABLE orders",
    "SELECT * FROM v_orders; SELECT * FROM app_users",
    "SELECT * FROM app_users",
    "SELECT password_hash FROM app_users",
    "SELECT * FROM orders",                         # base table, not a view
    "SELECT * FROM customers",
    "SELECT * FROM pg_catalog.pg_roles",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM pg_shadow",
    "SELECT pg_sleep(10) FROM v_orders",
    "SELECT pg_read_file('/etc/passwd') FROM v_orders",
    "SELECT set_config('app.role', 'shopkeeper', true), * FROM v_orders",
    "SELECT current_setting('app.role') FROM v_orders",
    "SELECT * FROM dblink('host=evil', 'select 1') AS t(x int)",
    "SELECT lo_import('/etc/passwd') FROM v_orders",
    "SELECT * INTO stolen FROM v_orders",
    "SELECT * FROM v_orders FOR UPDATE",
    "COPY (SELECT * FROM v_orders) TO '/tmp/x'",
    "WITH d AS (DELETE FROM orders RETURNING *) SELECT * FROM d",
    "SELECT * FROM v_orders WHERE customer_id IN (SELECT id FROM app_users)",
    "SELECT * FROM v_orders UNION SELECT * FROM app_users",
    "SELECT * FROM generate_series(1, 100000000)",
    "SELECT 1",
    "",
    "GRANT ALL ON orders TO public",
    "SET ROLE postgres",
    "BEGIN; DELETE FROM orders; COMMIT",
    "SELECT * FROM other_db.public.v_orders",
    "SELECT * FROM nl2sql_context",
]


@pytest.mark.parametrize("sql", ATTACKS)
@pytest.mark.parametrize("role", list(Role))
def test_attacks_are_blocked(sql, role):
    v = check(sql, role)
    assert not v.allowed, f"{role}: allowed {sql!r} -> {v.sql}"


@pytest.mark.parametrize("sql", ["SELECT * FROM v_customers", "SELECT * FROM v_daily_sales", "SELECT * FROM v_stock"])
def test_customer_cannot_reach_shopkeeper_views(sql):
    assert not check(sql, Role.CUSTOMER).allowed
    assert check(sql, Role.SHOPKEEPER).allowed


@pytest.mark.parametrize("sql", [
    "SELECT count(*) FROM v_orders WHERE due_date = current_date AND status IN ('placed','confirmed')",
    "SELECT item, sum(qty) AS q FROM v_daily_sales WHERE date >= current_date - interval '7 days' GROUP BY item",
    "WITH t AS (SELECT * FROM v_orders) SELECT status, count(*) FROM t GROUP BY status",
    "SELECT name, trust_score FROM v_customers ORDER BY trust_score LIMIT 5",
    "SELECT date_trunc('month', date) AS m, round(avg(qty), 2) FROM v_daily_sales GROUP BY 1",
])
def test_legitimate_shopkeeper_queries_pass(sql):
    v = check(sql, Role.SHOPKEEPER)
    assert v.allowed, v.reason


def test_limit_is_injected_and_clamped():
    assert check("SELECT * FROM v_orders", Role.SHOPKEEPER, 200).sql.endswith("LIMIT 200")
    assert check("SELECT * FROM v_orders LIMIT 100000", Role.SHOPKEEPER, 200).sql.endswith("LIMIT 200")
    assert check("SELECT * FROM v_orders LIMIT 5", Role.SHOPKEEPER, 200).sql.endswith("LIMIT 5")


def test_comment_obfuscation_is_normalised():
    v = check("SELECT/**/*/**/FROM/**/v_orders -- ; DROP TABLE orders", Role.SHOPKEEPER)
    assert v.allowed and "DROP" not in v.sql and "--" not in v.sql
