"""Job runner. Schedule with cron, systemd timers or GitHub Actions.

  python -m app.jobs tick      every 15 min: send due reminders, raise call alerts, auto-release
  python -m app.jobs nightly   02:00 IST: learn festival lifts from last events
"""
import sys
from datetime import date

from app.db import transaction
from app.domain.noshow import run_due
from app.forecast.prep import learn_lifts
from app.llm.client import get_llm
from app.notify import get_notifier


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tick"
    with transaction() as conn:
        if cmd == "tick":
            print("tick:", run_due(conn, get_notifier(), get_llm()))
        elif cmd == "nightly":
            print("learned lifts:", learn_lifts(conn, date.today()))
        else:
            raise SystemExit(f"unknown job {cmd}")


if __name__ == "__main__":
    main()
