"""Layer 3 of ADR-0001: even SQL that skips the firewall cannot escape the caller's rows."""
import psycopg
import pytest

from app.llm.text_to_sql import execute_readonly
from app.security.auth import Principal, Role

pytestmark = pytest.mark.db
CUST = Principal(100, "customer1", Role.CUSTOMER, customer_id=1)
SHOP = Principal(1, "shopkeeper", Role.SHOPKEEPER)
DELIV = Principal(2, "delivery1", Role.DELIVERY, staff_id=1)


def run(conn, p, sql):
    return execute_readonly(conn, p, sql)


def test_customer_sees_only_own_rows_even_on_base_tables(app_conn):
    assert run(app_conn, CUST, "select count(distinct customer_id) as n from v_orders")[0]["n"] == 1
    assert run(app_conn, CUST, "select count(distinct customer_id) as n from orders")[0]["n"] == 1
    assert run(app_conn, CUST, "select count(*) as n from v_customers")[0]["n"] == 1


def test_shopkeeper_sees_everything(app_conn):
    assert run(app_conn, SHOP, "select count(distinct customer_id) as n from v_orders")[0]["n"] > 100


def test_delivery_sees_only_assigned(app_conn):
    rows = run(app_conn, DELIV, "select distinct delivery_staff_id from v_orders")
    assert rows == [{"delivery_staff_id": 1}]


def test_set_config_cannot_escalate(app_conn):
    r = run(app_conn, CUST, "select set_config('app.role','shopkeeper',true) as x, "
                            "(select count(distinct customer_id) from orders) as n")
    assert r[0]["n"] == 1


@pytest.mark.parametrize("sql", [
    "select phone from customers",
    "select * from app_users",
    "select * from nl2sql_context",
    "delete from orders",
    "insert into nl2sql_context values (txid_current(), 'shopkeeper', null, null)",
    "update products set price_paise = 1",
])
def test_privileges_and_read_only(app_conn, sql):
    with pytest.raises(psycopg.Error):
        run(app_conn, CUST, sql)
    app_conn.rollback()


def test_context_row_is_never_committed(app_conn, owner_conn):
    run(app_conn, CUST, "select 1 from v_catalog limit 1")
    assert owner_conn.execute("select count(*) as n from nl2sql_context").fetchone()["n"] == 0
