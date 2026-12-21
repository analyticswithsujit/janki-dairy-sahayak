"""Orders to Excel (and optionally Google Sheets) for a shopkeeper who knows Excel, not SQL.

One-way: the database stays the source of truth and the workbook is rebuilt from it after every order
change (debounced) and by the job runner. Edits made in the sheet are not read back; changes go
through the app or WhatsApp, so the two can never disagree.

Sheets: "Aaj aur Kal" (what to pack), "Sabhi Orders", "Customers", "Maal aur Rate".
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

import psycopg

from app.config import get_settings
from app.timeutil import shop_today

log = logging.getLogger(__name__)

ORDER_COLS = ["Order #", "Tareekh", "Customer", "Phone", "Jagah", "Delivery pata", "Saaman", "Kul (₹)", "Advance (₹)",
              "Advance mila (₹)", "Status", "Delivery / Pickup", "Customer ne pakka kiya", "Channel"]
ORDER_SQL = """
select o.id, o.due_date, c.name, c.phone, c.locality,
       case when o.fulfilment = 'delivery' then concat_ws(', landmark: ', coalesce(o.delivery_address, c.address),
                                                         c.landmark) else '' end,
       string_agg(trim_scale(oi.qty)::text || case when p.unit = 'kg' then ' kg ' else ' pkt ' end
                  || p.name_en, ', ' order by oi.id) as items,
       o.total_paise / 100.0, o.advance_required_paise / 100.0, o.advance_paid_paise / 100.0,
       replace(o.status, '_', ' '), o.fulfilment,
       case when o.customer_confirmed_at is not null then 'haan' else '' end, o.channel
from orders o join customers c on c.id = o.customer_id
join order_items oi on oi.order_id = o.id join products p on p.id = oi.product_id
where {where}
group by o.id, c.id order by o.due_date {order}, o.id
"""


def _tables(conn: psycopg.Connection, today: date) -> dict[str, tuple[list[str], list[tuple]]]:
    def rows(sql, *args):
        cur = conn.cursor(row_factory=psycopg.rows.tuple_row)
        return cur.execute(sql, args).fetchall()

    soon = rows(ORDER_SQL.format(where="o.due_date between %s and %s and o.status not in ('cancelled','released')",
                                 order="asc"), today, today + timedelta(days=1))
    recent = rows(ORDER_SQL.format(where="o.due_date >= %s", order="desc"), today - timedelta(days=120))
    customers = rows("""select name, phone, segment,
                               case when profile_done_at is null then 'Jaankari baaki'
                                    else case tier when 'regular' then 'Regular ⭐' when 'naya' then 'Naya'
                                                   when 'dhyan_dein' then 'Dhyan dein' else 'Normal' end end,
                               locality, address, landmark, distance_km,
                               case when delivers_here then 'haan' else 'pickup' end,
                               fulfilled_count, no_show_count, trust, created_at::date
                        from customer_profile order by name""")
    areas = rows("""select l.name, l.distance_km,
                           case when l.distance_km <= (select (value #>> '{}')::numeric from settings
                                                       where key = 'delivery_radius_km') then 'haan' else 'pickup' end,
                           count(c.id)
                      from localities l left join customers c on c.locality = l.name
                     group by l.name, l.distance_km order by l.distance_km, l.name""")
    stock = rows("select name_en, name_hi, unit, price_paise / 100.0, stock_qty, "
                 "coalesce(no_advance_max_qty::text, 'setting') from products where active order by item, name_en")
    return {
        "Aaj aur Kal": (ORDER_COLS, soon),
        "Sabhi Orders": (ORDER_COLS, recent),
        "Customers": (["Naam", "Phone", "Type", "Grahak", "Area", "Pata", "Landmark", "Doori (km)", "Delivery",
                       "Orders poore", "No-show", "Bharosa (0-1)", "Pehli baar"], customers),
        "Maal aur Rate": (["Item", "Naam (Hindi)", "Unit", "Rate (₹)", "Stock", "Bina advance max"], stock),
        "Delivery area": (["Area", "Doori (km)", "Delivery", "Customers"], areas),
    }


def build_workbook(conn: psycopg.Connection, today: date | None = None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    today = today or shop_today()
    wb = Workbook()
    wb.remove(wb.active)
    head_fill = PatternFill("solid", fgColor="8A4B0F")
    for title, (cols, data) in _tables(conn, today).items():
        ws = wb.create_sheet(title)
        ws.append(cols)
        for r in data:
            ws.append([float(v) if hasattr(v, "as_integer_ratio") and not isinstance(v, int | float) else v for v in r])
        for cell in ws[1]:
            cell.font, cell.fill = Font(bold=True, color="FFFFFF"), head_fill
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, col in enumerate(cols, start=1):
            width = max([len(str(col))] + [len(str(r[i - 1])) for r in data[:300] if r[i - 1] is not None])
            ws.column_dimensions[get_column_letter(i)].width = min(max(10, width + 2), 60)
            if "₹" in col:
                for c in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                    c[0].number_format = '"₹"#,##0'
            if col == "Tareekh":
                for c in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                    c[0].number_format = "dd-mmm-yyyy"
    return wb


def export_excel(conn: psycopg.Connection, path: Path, today: date | None = None) -> Path:
    """Write atomically, so a shopkeeper opening the file never sees half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = build_workbook(conn, today)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".xlsx")
    os.close(fd)
    wb.save(tmp)
    os.chmod(tmp, 0o644)   # mkstemp creates 0600; the shopkeeper's tools must be able to read it
    os.replace(tmp, path)
    return path


def export_google_sheet(conn: psycopg.Connection, sheet_key: str, credentials_file: str) -> None:
    """Same tables into a Google Sheet (service account must be shared on the sheet as Editor)."""
    import gspread
    gc = gspread.service_account(filename=credentials_file)
    sh = gc.open_by_key(sheet_key)
    existing = {ws.title: ws for ws in sh.worksheets()}
    for title, (cols, data) in _tables(conn, shop_today()).items():
        values = [cols] + [[(str(v) if isinstance(v, date) else (float(v) if hasattr(v, "as_integer_ratio") else v))
                            for v in r] for r in data]
        ws = existing.get(title) or sh.add_worksheet(title, rows=max(100, len(values) + 10), cols=len(cols))
        ws.clear()
        ws.update(values, "A1")


def sync_now() -> None:
    from app.db import transaction
    s = get_settings()
    with transaction() as conn:
        export_excel(conn, Path(s.sheet_export_path))
        if s.google_sheet_key and s.google_credentials_file:
            export_google_sheet(conn, s.google_sheet_key, s.google_credentials_file)


class _Debouncer:
    """Many orders in a burst -> one rebuild a few seconds later."""

    def __init__(self, delay_s: float = 3.0):
        self.delay_s, self._timer, self._lock = delay_s, None, threading.Lock()

    def request(self) -> None:
        if not get_settings().sheet_sync:
            return
        with self._lock:
            if self._timer is None:
                self._timer = threading.Timer(self.delay_s, self._run)
                self._timer.daemon = True
                self._timer.start()

    def _run(self) -> None:
        with self._lock:
            self._timer = None
        try:
            sync_now()
        except Exception:
            log.exception("sheet sync failed")


request_sync = _Debouncer().request
