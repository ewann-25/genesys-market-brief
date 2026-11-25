"""NSE trading-day logic: weekends + the editable holidays.json file."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from brief.config import HOLIDAYS_PATH

IST = timezone(timedelta(hours=5, minutes=30))


def now_ist() -> datetime:
    return datetime.now(IST)


def today_ist() -> date:
    return now_ist().date()


class TradingCalendar:
    def __init__(self, path: Path = HOLIDAYS_PATH):
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        self.holidays: dict[date, str] = {}
        self.years: dict[int, dict] = {}
        for key, block in raw.items():
            if not key.isdigit():
                continue  # skip "_readme" etc.
            self.years[int(key)] = block
            for h in block.get("holidays", []):
                self.holidays[date.fromisoformat(h["date"])] = h["name"]

    # --- basic checks -------------------------------------------------
    def is_trading_day(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays

    def holiday_name(self, d: date) -> str | None:
        return self.holidays.get(d)

    def previous_trading_day(self, d: date) -> date:
        """Most recent trading day strictly before d."""
        p = d - timedelta(days=1)
        while not self.is_trading_day(p):
            p -= timedelta(days=1)
        return p

    def weekday_holidays_between(self, start: date, end: date) -> list[tuple[date, str]]:
        """Listed holidays strictly between two dates (used for the 'markets were closed' note)."""
        return sorted((d, n) for d, n in self.holidays.items() if start < d < end and d.weekday() < 5)

    # --- housekeeping warnings ----------------------------------------
    def year_status(self, year: int) -> str:
        """'ok', 'provisional' or 'missing' for a given calendar year."""
        block = self.years.get(year)
        if block is None:
            return "missing"
        return "provisional" if block.get("provisional") else "ok"
