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
class Extra:
    """A tile in the "Beyond the Nifty" strip (VIX, USD/INR, gold, crude, US market)."""
    name: str
    value: float
    prev: float
    decimals: int = 2
    neutral: bool = False

    @property
    def pct(self) -> float:
        return (self.value / self.prev - 1) * 100.0


@dataclass
class MarketSnapshot:
    as_of: date                                  # the trading day the numbers are from
    indices: list[Quote]                         # Nifty 50, Sensex, Bank Nifty (config order)
    sectors: list[Quote]                         # sector indices that loaded successfully
    trend: list[tuple[date, float]]              # last N Nifty 50 closes, oldest first
    warnings: list[str] = field(default_factory=list)
    extras: list[Extra] = field(default_factory=list)
    period: str = "day"                          # "day" = vs previous close; "week" = vs last week's close

    @property
    def nifty(self) -> Quote:
        return self.indices[0]


# ----------------------------------------------------------------------
# Fetching
# ----------------------------------------------------------------------
def _default_history(ticker: str):
    """Daily history for one ticker. Imported lazily so tests don't need network."""
    import yfinance as yf

    t = yf.Ticker(ticker)
    daily = t.history(period="1mo", interval="1d", auto_adjust=False)
    try:
        hourly = t.history(period="10d", interval="1h", auto_adjust=False)
    except Exception:  # noqa: BLE001 – the gap fill is best-effort
        return daily
    return fill_daily_gaps(daily, hourly, ticker)


def fill_daily_gaps(daily, hourly, label: str = ""):
    """Yahoo sometimes drops a whole day from the daily series (e.g. 15 Dec 2026) while the hourly
    series still has it. Without that row, the next day's change silently covers two sessions.
    Missing days that fall *between* existing daily rows are filled with that day's last hourly
    close; nothing is added after the latest daily row."""
    if daily is None or len(daily) == 0 or hourly is None or len(hourly) == 0 or "Close" not in hourly:
        return daily
    import pandas as pd

    have = {ts.date() for ts in daily.index}
    last_daily = max(have)
    extra = {}
    for ts, close in hourly["Close"].items():
        d = ts.date()
        if d in have or d >= last_daily or not math.isfinite(float(close)):
            continue
        extra[d] = (ts, float(close))  # later bars of the same day win → last hourly close
    if not extra:
        return daily
    tz = daily.index.tz
    rows = pd.DataFrame(
        {"Close": [c for _, c in extra.values()]},
        index=pd.DatetimeIndex([pd.Timestamp(d).tz_localize(tz) if tz else pd.Timestamp(d) for d in extra]),
    )
    log.warning("%s: Yahoo's daily data is missing %s – filled from hourly data",
                label or "ticker", ", ".join(str(d) for d in sorted(extra)))
    return pd.concat([daily, rows]).sort_index()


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
    period: str = "day",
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
            cutoff = today + timedelta(days=1) if include_today else today
            snap = _fetch_once(cfg, cutoff, history_fn, period)
            if expect_as_of and snap.as_of < expect_as_of:
                raise MarketDataError(f"closing data for {expect_as_of} is not published yet (latest is {snap.as_of})")
            snap.extras = fetch_extras(cfg, cutoff, snap.as_of, history_fn, period)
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


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _prev_close(closes: list[tuple[date, float]], as_of: date, period: str) -> float | None:
    """Previous session's close (day) or the last close before this week started (week)."""
    if period == "week":
        before = [c for d, c in closes if d < week_start(as_of)]
        return before[-1] if before else None
    return closes[-2][1] if len(closes) >= 2 else None


def _fetch_once(cfg: dict[str, Any], today: date, history_fn, period: str = "day") -> MarketSnapshot:
    """`today` here is the cut-off: only bars dated strictly before it are used."""
    mcfg = cfg["market"]
    warnings: list[str] = []

    # --- main indices (required unless marked optional) ---
    index_series: list[tuple[dict, list[tuple[date, float]]]] = []
    for item in mcfg["indices"]:
        try:
            closes = _clean_closes(history_fn(item["ticker"]), before=today)
        except Exception as exc:  # noqa: BLE001
            if item.get("optional"):
                warnings.append(f"{item['name']} skipped: {exc}")
                continue
            raise
        if len(closes) < 2:
            if item.get("optional"):
                warnings.append(f"{item['name']} ({item['ticker']}) skipped: no recent data")
                continue
            raise MarketDataError(f"{item['name']} ({item['ticker']}): no recent data returned")
        index_series.append((item, closes))

    # The reference trading day is Nifty 50's latest close.
    as_of = index_series[0][1][-1][0]
    indices: list[Quote] = []
    for item, closes in index_series:
        prev = _prev_close(closes, as_of, period)
        if closes[-1][0] != as_of or prev is None:
            if item.get("optional"):
                warnings.append(f"{item['name']} skipped: no data for {as_of}")
                continue
            raise MarketDataError(
                f"{item['name']} latest close is {closes[-1][0]}, but Nifty 50's is {as_of} – data not in sync yet"
            )
        indices.append(Quote(item["name"], item["ticker"], closes[-1][1], prev, as_of))

    # --- sectors (optional individually, but need a minimum count) ---
    sectors: list[Quote] = []
    for item in mcfg["sectors"]:
        try:
            closes = _clean_closes(history_fn(item["ticker"]), before=today)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Sector {item['name']} skipped: {exc}")
            continue
        prev = _prev_close(closes, as_of, period) if closes else None
        if len(closes) < 2 or closes[-1][0] != as_of or prev is None:
            warnings.append(f"Sector {item['name']} ({item['ticker']}) skipped: no data for {as_of}")
            continue
        sectors.append(Quote(item["name"], item["ticker"], closes[-1][1], prev, as_of))

    # --- trend: last N closes (day) or last week's close + this week's sessions (week) ---
    nifty = index_series[0][1]
    if period == "week":
        last_week = [x for x in nifty if x[0] < week_start(as_of)][-1:]
        trend = last_week + [x for x in nifty if x[0] >= week_start(as_of)]
    else:
        trend = nifty[-int(mcfg.get("trend_days", 5)):]

    for w in warnings:
        log.warning(w)
    return MarketSnapshot(as_of=as_of, indices=indices, sectors=sectors, trend=trend, warnings=warnings,
                          period=period)


def fetch_extras(cfg: dict[str, Any], cutoff: date, as_of: date, history_fn, period: str = "day") -> list[Extra]:
    """Tiles for the "Beyond the Nifty" strip. Never raises: a tile that fails is simply left out,
    and the whole strip is hidden if fewer than 3 load."""
    out: list[Extra] = []
    limit = 40.0 if period == "week" else 25.0
    for item in cfg["market"].get("extras", []):
        try:
            closes = _clean_closes(history_fn(item["ticker"]), before=cutoff)
            prev = _prev_close(closes, as_of if period == "week" else closes[-1][0], period) if closes else None
            if not closes or prev is None:
                raise ValueError("no recent data")
            e = Extra(item["name"], closes[-1][1], prev, int(item.get("decimals", 2)), bool(item.get("neutral")))
            if not (math.isfinite(e.pct) and abs(e.pct) < limit):
                raise ValueError(f"implausible move {e.pct:.1f}%")
            out.append(e)
        except Exception as exc:  # noqa: BLE001
            log.warning("Strip tile %s skipped: %s", item["name"], exc)
    return out if len(out) >= 3 else []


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
    required = [i for i in mcfg["indices"] if not i.get("optional")]
    have = {q.ticker for q in snap.indices}
    if any(i["ticker"] not in have for i in required):
        raise MarketDataError("One or more main indices are missing")
    for q in snap.indices:
        _check_quote(q)
    for q in snap.sectors:
        _check_quote(q)
    if len(snap.sectors) < int(mcfg.get("min_sectors", 4)):
        raise MarketDataError(f"Only {len(snap.sectors)} sector indices loaded (need {mcfg.get('min_sectors', 4)})")
    n = int(mcfg.get("trend_days", 5)) if snap.period == "day" else 2
    if len(snap.trend) < n:
        raise MarketDataError(f"Trend chart needs {n} Nifty closes, got {len(snap.trend)}")
    if any((not math.isfinite(v)) or v <= 0 for _, v in snap.trend):
        raise MarketDataError("Trend data contains invalid values")
    if snap.trend[-1][0] != snap.as_of:
        raise MarketDataError("Trend data does not end on the reporting day")
