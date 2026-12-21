"""The shop's clock. Containers run in UTC, where date.today() flips at 05:30 IST, so a same-day order
placed at 2 AM in Patna would count as "yesterday". Always ask for the shop's date instead."""
from datetime import date, datetime
from functools import cache
from zoneinfo import ZoneInfo

from app.config import get_settings


@cache
def shop_tz() -> ZoneInfo:
    return ZoneInfo(get_settings().shop_timezone)


def shop_now() -> datetime:
    return datetime.now(shop_tz())


def shop_today() -> date:
    return shop_now().date()
