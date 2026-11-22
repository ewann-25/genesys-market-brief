"""Fetches index data from Yahoo Finance (free, via yfinance) and validates it.

Golden rule: if anything looks wrong we raise MarketDataError. The caller then
emails YOU an alert instead of sending Dad an image with missing/zero values.
"""
from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable

log = logging.getLogger(__name__)

# An index moving more than this in one day is treated as bad data, not news.
# (NSE's market-wide circuit breaker halts trading at 10/15/20%.)
MAX_SANE_DAILY_MOVE_PCT = 20.0


class MarketDataError(Exception):
    """Market data is missing, stale or implausible – do not send the brief."""


@dataclass
class Quote:
    name: str
    ticker: str
    close: float
    prev_close: float
    as_of: date

    @property
    def change(self) -> float:
        return self.close - self.prev_close

    @property
    def pct(self) -> float:
        return (self.close / self.prev_close - 1.0) * 100.0


@dataclass
class MarketSnapshot:
    as_of: date                                  # the trading day the numbers are from
    indices: list[Quote]                         # Nifty 50, Sensex, Bank Nifty (config order)
    sectors: list[Quote]                         # sector indices that loaded successfully
    trend: list[tuple[date, float]]              # last N Nifty 50 closes, oldest first
    warnings: list[str] = field(default_factory=list)

    @property
    def nifty(self) -> Quote:
        return self.indices[0]


# ----------------------------------------------------------------------
# Fetching
# ----------------------------------------------------------------------
def _default_history(ticker: str):
    """Daily history for one ticker. Imported lazily so tests don't need network."""
    import yfinance as yf

    return yf.Ticker(ticker).history(period="1mo", interval="1d", auto_adjust=False)


def _clean_closes(df, before: date) -> list[tuple[date, float]]:
    """Return [(date, close)] for valid rows strictly before `before` (drops any live 'today' bar)."""
    if df is None or len(df) == 0 or "Close" not in df:
        return []
    out: dict[date, float] = {}
    for ts, close in df["Close"].items():
        try:
            d = ts.date()
            c = float(close)
        except Exception:  # noqa: BLE001 – any odd row is simply skipped
            continue
        if d >= before or not math.isfinite(c) or c <= 0:
            continue
        out[d] = c  # later duplicates for the same date win
    return sorted(out.items())


def fetch_snapshot(
    cfg: dict[str, Any],
    today: date,
    history_fn: Callable[[str], Any] = _default_history,
    *,
    include_today: bool = False,
    expect_as_of: date | None = None,
) -> MarketSnapshot:
    """Fetch everything with retries. Raises MarketDataError after the last attempt fails.

    include_today: use today's daily bar too (evening edition, after the market has closed).
    expect_as_of:  the trading day the data MUST end on; if Yahoo hasn't published it yet we retry.
    """
    mcfg = cfg["market"]
    attempts = int(mcfg.get("retries", 3))
    delay = float(mcfg.get("retry_delay_seconds", 60))
    last_err: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            log.info("Fetching market data (attempt %d/%d)…", attempt, attempts)
            snap = _fetch_once(cfg, today + timedelta(days=1) if include_today else today, history_fn)
            if expect_as_of and snap.as_of < expect_as_of:
                raise MarketDataError(f"closing data for {expect_as_of} is not published yet (latest is {snap.as_of})")
            validate_snapshot(snap, cfg)
            log.info("Market data OK – as of %s", snap.as_of.isoformat())
            return snap
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            log.warning("Attempt %d failed: %s", attempt, exc)
            if attempt < attempts:
                log.info("Waiting %.0f s before retrying…", delay)
                time.sleep(delay)
    raise MarketDataError(f"Market data failed after {attempts} attempts. Last error: {last_err}")


def _fetch_once(cfg: dict[str, Any], today: date, history_fn) -> MarketSnapshot:
    """`today` here is the cut-off: only bars dated strictly before it are used."""
    mcfg = cfg["market"]
    warnings: list[str] = []

    # --- main indices (all required) ---
    index_series: list[tuple[dict, list[tuple[date, float]]]] = []
    for item in mcfg["indices"]:
        closes = _clean_closes(history_fn(item["ticker"]), before=today)
        if len(closes) < 2:
            raise MarketDataError(f"{item['name']} ({item['ticker']}): no recent data returned")
        index_series.append((item, closes))

    # The reference trading day is Nifty 50's latest close.
    as_of = index_series[0][1][-1][0]
    indices: list[Quote] = []
    for item, closes in index_series:
        if closes[-1][0] != as_of:
            raise MarketDataError(
                f"{item['name']} latest close is {closes[-1][0]}, but Nifty 50's is {as_of} – data not in sync yet"
            )
        indices.append(Quote(item["name"], item["ticker"], closes[-1][1], closes[-2][1], as_of))

    # --- sectors (optional individually, but need a minimum count) ---
    sectors: list[Quote] = []
    for item in mcfg["sectors"]:
        try:
            closes = _clean_closes(history_fn(item["ticker"]), before=today)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Sector {item['name']} skipped: {exc}")
            continue
        if len(closes) < 2 or closes[-1][0] != as_of:
            warnings.append(f"Sector {item['name']} ({item['ticker']}) skipped: no data for {as_of}")
            continue
        sectors.append(Quote(item["name"], item["ticker"], closes[-1][1], closes[-2][1], as_of))

    # --- 5-day trend ---
    n = int(mcfg.get("trend_days", 5))
    trend = index_series[0][1][-n:]

    for w in warnings:
        log.warning(w)
    return MarketSnapshot(as_of=as_of, indices=indices, sectors=sectors, trend=trend, warnings=warnings)


# ----------------------------------------------------------------------
# Validation – "never send an image with missing or zero values"
# ----------------------------------------------------------------------
def _check_quote(q: Quote) -> None:
    for label, v in (("close", q.close), ("previous close", q.prev_close)):
        if v is None or not math.isfinite(v) or v <= 0:
            raise MarketDataError(f"{q.name}: invalid {label} ({v})")
    if not math.isfinite(q.pct):
        raise MarketDataError(f"{q.name}: invalid % change")
    if abs(q.pct) > MAX_SANE_DAILY_MOVE_PCT:
        raise MarketDataError(f"{q.name}: implausible move of {q.pct:.2f}% – treating as bad data")


def validate_snapshot(snap: MarketSnapshot, cfg: dict[str, Any]) -> None:
    mcfg = cfg["market"]
    if len(snap.indices) != len(mcfg["indices"]):
        raise MarketDataError("One or more main indices are missing")
    for q in snap.indices:
        _check_quote(q)
    for q in snap.sectors:
        _check_quote(q)
    if len(snap.sectors) < int(mcfg.get("min_sectors", 4)):
        raise MarketDataError(f"Only {len(snap.sectors)} sector indices loaded (need {mcfg.get('min_sectors', 4)})")
    n = int(mcfg.get("trend_days", 5))
    if len(snap.trend) < n:
        raise MarketDataError(f"Trend chart needs {n} Nifty closes, got {len(snap.trend)}")
    if any((not math.isfinite(v)) or v <= 0 for _, v in snap.trend):
        raise MarketDataError("Trend data contains invalid values")
    if snap.trend[-1][0] != snap.as_of:
        raise MarketDataError("Trend data does not end on the reporting day")
