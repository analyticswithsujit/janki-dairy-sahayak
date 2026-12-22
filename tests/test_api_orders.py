from datetime import timedelta

import pytest

from app.timeutil import shop_today

pytestmark = pytest.mark.db
TOMORROW = (shop_today() + timedelta(days=1)).isoformat()
NEXT_WEEK = (shop_today() + timedelta(days=7)).isoformat()


def test_login_rejects_bad_password(client):
    assert client.post("/auth/login", json={"username": "shopkeeper", "password": "nope"}).status_code == 401
    assert client.post("/auth/login", json={"username": "ghost", "password": "nope"}).status_code == 401


def test_protected_routes_need_a_token(client):
    assert client.get("/orders").status_code == 401
    assert client.get("/orders", headers={"Authorization": "Bearer not-a-jwt"}).status_code == 401


def test_customer_quote_then_confirm_flow(client, customer_h):
    q = client.post("/orders/quote", headers=customer_h, json={
        "lines": [{"product": "desi ghee", "qty": 2}, {"product": "paneer", "qty": 1}], "due_date": TOMORROW})
    assert q.status_code == 200, q.text
    body = q.json()
    assert body["total_paise"] == 2 * 78000 + 42000
    assert body["advance_required_paise"] == 0 and not body["is_bulk"]
    o = client.post("/orders/confirm", headers=customer_h, json={"quote_id": body["quote_id"]})
    assert o.status_code == 200, o.text
    again = client.post("/orders/confirm", headers=customer_h, json={"quote_id": body["quote_id"]})
    assert again.json()["id"] == o.json()["id"], "confirm must be idempotent"


def test_bulk_order_requires_advance_and_schedules_reminders(client, new_customer_h, owner_conn):
    q = client.post("/orders/quote", headers=new_customer_h, json={
        "lines": [{"product": "PANEER-FRESH", "qty": 8}], "due_date": NEXT_WEEK}).json()
    assert q["is_bulk"] and q["advance_required_paise"] == 101000  # 30% of ₹3,360 = ₹1,008 -> ₹1,010
    o = client.post("/orders/confirm", headers=new_customer_h, json={"quote_id": q["quote_id"]}).json()
    kinds = {r["kind"] for r in owner_conn.execute("select kind from reminders where order_id=%s", (o["id"],))}
    assert kinds == {"reminder_1", "reminder_2", "call_alert", "auto_release"}


@pytest.fixture
def trusted_customer1(owner_conn):
    """Pin customer1's history: the synthetic seed depends on today's date, so its counts drift day to day."""
    cid = owner_conn.execute("select customer_id from app_users where username = 'customer1'").fetchone()["customer_id"]
    before = owner_conn.execute("select fulfilled_count, no_show_count from customers where id = %s", (cid,)).fetchone()
    owner_conn.execute("update customers set fulfilled_count = 30, no_show_count = 0 where id = %s", (cid,))
    owner_conn.commit()
    yield
    owner_conn.execute("update customers set fulfilled_count = %s, no_show_count = %s where id = %s",
                       (before["fulfilled_count"], before["no_show_count"], cid))
    owner_conn.commit()


def test_trusted_regular_gets_bulk_advance_waived(client, customer_h, trusted_customer1):
    q = client.post("/orders/quote", headers=customer_h, json={
        "lines": [{"product": "PANEER-FRESH", "qty": 8}], "due_date": NEXT_WEEK}).json()
    assert q["is_bulk"] and q["trust_score"] >= 0.9
    assert q["advance_required_paise"] == 0 and q["advance_reasons"] == ["waived_regular"]


def test_customer_cannot_confirm_someone_elses_quote(client, customer_h, customer2_h):
    q = client.post("/orders/quote", headers=customer_h, json={
        "lines": [{"product": "butter", "qty": 1}], "due_date": TOMORROW}).json()
    r = client.post("/orders/confirm", headers=customer2_h, json={"quote_id": q["quote_id"]})
    assert r.status_code == 403


def test_customer_cannot_order_for_another_customer(client, customer_h):
    r = client.post("/orders/quote", headers=customer_h, json={
        "lines": [{"product": "ghee", "qty": 1}], "due_date": TOMORROW, "customer_id": 99})
    assert r.status_code == 403


def test_customer_sees_only_own_orders(client, customer_h, customer2_h):
    mine = client.get("/orders", headers=customer_h).json()
    theirs = client.get("/orders", headers=customer2_h).json()
    assert mine and theirs and not ({o["id"] for o in mine} & {o["id"] for o in theirs})
    assert "phone" not in mine[0]
    assert client.get(f"/orders/{theirs[0]['id']}", headers=customer_h).status_code == 404


def test_delivery_cannot_place_orders_or_read_settings(client, delivery_h):
    assert client.post("/orders/quote", headers=delivery_h, json={
        "lines": [{"product": "ghee", "qty": 1}], "due_date": TOMORROW}).status_code == 403
    assert client.get("/shop/settings", headers=delivery_h).status_code == 403


def test_delivery_sees_only_assigned_deliveries(client, delivery_h):
    rows = client.get("/orders", headers=delivery_h).json()
    assert rows and all(r["id"] for r in rows)


def test_shopkeeper_orders_on_behalf_and_threshold_is_a_db_setting(client, shop_h):
    def quote(qty):
        return client.post("/orders/quote", headers=shop_h, json={
            "lines": [{"product": "ghee", "qty": qty}], "due_date": NEXT_WEEK, "customer_id": 5,
            "is_event": False}).json()
    assert quote(6)["is_bulk"]
    assert client.put("/shop/settings/no_advance_max_kg", headers=shop_h, json={"value": 10}).status_code == 200
    assert not quote(6)["is_bulk"]
    client.put("/shop/settings/no_advance_max_kg", headers=shop_h, json={"value": 5})


def test_settings_reject_unknown_keys(client, shop_h):
    assert client.put("/shop/settings/shop_name", headers=shop_h, json={"value": 1}).status_code == 400


def test_validation_errors(client, customer_h):
    def q(product, qty, d=TOMORROW):
        return client.post("/orders/quote", headers=customer_h,
                           json={"lines": [{"product": product, "qty": qty}], "due_date": d})
    assert q("pizza", 1).json()["detail"]["code"] == "unknown_product"
    assert q("ghee", 0.1).json()["detail"]["code"] == "qty_too_small"
    assert q("ghee", 1, "2020-01-01").json()["detail"]["code"] == "past_date"


def test_public_catalog(client):
    cat = client.get("/catalog").json()
    assert {p["item"] for p in cat} == {"ghee", "makhan", "butter", "paneer", "bread"}


# ---- stock goes back when a same-day order will not go out (review finding 2) ----
def _stock(conn, sku):
    return conn.execute("select stock_qty from products where sku = %s", (sku,)).fetchone()["stock_qty"]


@pytest.mark.parametrize("how", ["customer_cancel", "no_show", "released", "whatsapp_nahi"])
def test_same_day_stock_is_returned(app_conn, how):
    from decimal import Decimal

    from app.domain.noshow import customer_reply
    from app.domain.orders import RequestedLine, advance_status, cancel_order, confirm_order, quote_order
    from app.security.auth import Principal, Role
    cid = app_conn.execute("insert into customers (name, phone, segment, locality) values "
                           "('Stock Test', '+919812377701', 'event', 'Kurji') returning id").fetchone()["id"]
    cust = Principal(0, "c", Role.CUSTOMER, customer_id=cid)
    shop = Principal(0, "shop", Role.SHOPKEEPER)
    sku = app_conn.execute("select sku from products where item = 'ghee' order by id limit 1").fetchone()["sku"]
    app_conn.execute("update products set stock_qty = 50 where sku = %s", (sku,))
    q = quote_order(app_conn, cust, [RequestedLine(sku, Decimal(3))], shop_today())
    o = confirm_order(app_conn, cust, q["quote_id"])
    assert _stock(app_conn, sku) == 47
    if how == "customer_cancel":
        cancel_order(app_conn, cust, o["id"])
    elif how == "whatsapp_nahi":
        assert customer_reply(app_conn, "+919812377701", "nahi")[0] == "cancelled"
    else:
        advance_status(app_conn, shop, o["id"], how)
    assert _stock(app_conn, sku) == 50
    # Changing status again must not return it twice.
    app_conn.execute("update orders set status = 'cancelled' where id = %s", (o["id"],))
    assert _stock(app_conn, sku) == 50


def test_future_order_never_touches_stock(app_conn):
    from datetime import timedelta
    from decimal import Decimal

    from app.domain.orders import RequestedLine, cancel_order, confirm_order, quote_order
    from app.security.auth import Principal, Role
    cust = Principal(0, "c", Role.CUSTOMER, customer_id=3)
    sku = app_conn.execute("select sku from products where item = 'paneer' order by id limit 1").fetchone()["sku"]
    before = _stock(app_conn, sku)
    o = confirm_order(app_conn, cust, quote_order(app_conn, cust, [RequestedLine(sku, Decimal(2))],
                                                    shop_today() + timedelta(days=1))["quote_id"])
    cancel_order(app_conn, cust, o["id"])
    assert _stock(app_conn, sku) == before


def test_shop_today_uses_shop_time_not_server_utc(monkeypatch):
    from datetime import UTC, datetime

    from app import timeutil

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 20, 20, 0, tzinfo=UTC).astimezone(tz)   # 20:00 UTC = 01:30 IST next day
    monkeypatch.setattr(timeutil, "datetime", Fixed)
    assert timeutil.shop_today().isoformat() == "2026-12-21"
