"""Job runner. Schedule with cron, systemd timers or GitHub Actions.

  python -m app.jobs tick      every 15 min: send due reminders, raise call alerts, auto-release
  python -m app.jobs nightly   02:00 IST: learn festival lifts from last events
  python -m app.jobs sheet     rebuild the shopkeeper's Excel / Google Sheet now
"""
import sys

from app.db import close_pool, transaction
from app.domain.noshow import run_due
from app.forecast.prep import learn_lifts
from app.llm.client import get_llm
from app.notify import get_notifier
from app.security.ratelimit import cleanup as cleanup_rate_limits
from app.sheets.export import sync_now
from app.timeutil import shop_today


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tick"
    if cmd not in ("tick", "nightly", "sheet"):
        raise SystemExit(f"unknown job {cmd}")
    try:
        if cmd != "sheet":
            with transaction() as conn:
                if cmd == "tick":
                    print("tick:", run_due(conn, get_notifier(), get_llm()))
                    print("rate-limit windows dropped:", cleanup_rate_limits(conn))
                else:
                    print("learned lifts:", learn_lifts(conn, shop_today()))
        if cmd in ("tick", "sheet"):
            sync_now()
            print("sheet: exported")
    finally:
        close_pool()


if __name__ == "__main__":
    main()
