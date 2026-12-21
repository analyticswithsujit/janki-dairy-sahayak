
import pytest
from openpyxl import load_workbook

from app.sheets.export import export_excel
from app.timeutil import shop_today

pytestmark = pytest.mark.db


def test_excel_has_the_shopkeepers_sheets(app_conn, tmp_path):
    path = export_excel(app_conn, tmp_path / "orders.xlsx", shop_today())
    wb = load_workbook(path)
    assert wb.sheetnames == ["Aaj aur Kal", "Sabhi Orders", "Customers", "Maal aur Rate", "Delivery area"]
    orders = wb["Sabhi Orders"]
    assert [c.value for c in orders[1]][:3] == ["Order #", "Tareekh", "Customer"]
    assert orders.max_row > 100 and orders.freeze_panes == "A2"
    first = [c.value for c in orders[2]]
    assert " kg " in first[6] or " pkt " in first[6]      # items written in words, e.g. "2.5 kg Malai paneer"
    assert isinstance(first[7], int | float)               # rupees as numbers, so SUM() works in Excel
    assert wb["Customers"].max_row == app_conn.execute("select count(*) n from customers").fetchone()["n"] + 1


def test_new_order_appears_after_export(app_conn, tmp_path):
    from datetime import timedelta
    from decimal import Decimal

    from app.domain.orders import RequestedLine, confirm_order, quote_order
    from app.security.auth import Principal, Role
    p = Principal(0, "c", Role.CUSTOMER, customer_id=3)
    o = confirm_order(app_conn, p, quote_order(app_conn, p, [RequestedLine("ghee", Decimal(1))],
                                               shop_today() + timedelta(days=1))["quote_id"])
    wb = load_workbook(export_excel(app_conn, tmp_path / "o.xlsx"))
    rows = {r[0].value: r[6].value for r in wb["Aaj aur Kal"].iter_rows(min_row=2)}
    assert o["id"] in rows


def test_half_kilo_is_written_as_half_not_rounded(app_conn, tmp_path):
    # Regression: to_char(qty, 'FM999990.###') rounded 0.5 kg to "1 kg" because '#' is not a Postgres digit pattern.
    from datetime import timedelta
    from decimal import Decimal

    from app.domain.orders import RequestedLine, confirm_order, quote_order
    from app.security.auth import Principal, Role
    p = Principal(0, "c", Role.CUSTOMER, customer_id=3)
    o = confirm_order(app_conn, p, quote_order(app_conn, p, [RequestedLine("ghee", Decimal("0.5"))],
                                               shop_today() + timedelta(days=1))["quote_id"])
    wb = load_workbook(export_excel(app_conn, tmp_path / "h.xlsx"))
    rows = {r[0].value: r[6].value for r in wb["Aaj aur Kal"].iter_rows(min_row=2)}
    assert rows[o["id"]].startswith("0.5 kg ")


def test_shopkeeper_download_and_role_check(client, shop_h, customer_h):
    r = client.get("/shop/export.xlsx", headers=shop_h)
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert client.get("/shop/export.xlsx", headers=customer_h).status_code == 403
