"""Fake market data for testing edge cases (--scenario NAME). Never used in real sends."""
from __future__ import annotations

from datetime import date, timedelta

from brief.market import Extra, MarketSnapshot, Quote
from brief.news import Headline
from brief.trading_calendar import TradingCalendar

SCENARIOS = ("big_up", "big_down", "holiday", "rss_fail", "flat", "stress")

# (index pct, sector pcts) per scenario – sector order: IT, Pharma, Auto, FMCG, Metal, Realty
_MOVES = {
    "big_up":   (2.35, [1.10, 0.62, 2.85, 0.35, 3.90, 4.60]),
    "big_down": (-2.80, [-3.40, -0.85, -2.60, -0.40, -4.75, -5.20]),
    "holiday":  (0.42, [-0.65, 0.95, 0.30, -0.15, 1.35, -1.05]),
    "rss_fail": (-0.38, [0.55, -0.20, -0.85, 0.12, -1.40, 0.70]),
    "flat":     (0.04, [0.08, -0.03, 0.15, -0.10, 0.02, -0.06]),
    "stress":   (-1.27, [-11.92, 13.40, -0.01, 0.00, -2.22, 9.99]),
}

_BASE = {"Nifty 50": 25800.60, "Sensex": 83919.71, "Bank Nifty": 64635.20, "Midcap 150": 22725.30,
         "Smallcap 250": 18051.10}
_EXTRA_BASE = {"India VIX": 15.31, "USD / INR": 92.87, "Gold $/oz": 3776.8, "Brent $": 90.62, "US S&P 500": 6874.2}
_SECTOR_BASE = {"IT": 31322.65, "Pharma": 28386.90, "Auto": 28787.65, "FMCG": 48535.70, "Metal": 12271.10,
                "Realty": 938.90}

_HEADLINES = {
    "default": [
        Headline("Foreign investors turn net buyers for third straight session", "ET Markets"),
        Headline("RBI keeps repo rate unchanged, retains neutral stance", "Mint"),
        Headline("Rupee strengthens against US dollar on steady inflows", "Business Standard"),
    ],
    "stress": [
        Headline("SEBI tightens disclosure norms for large listed companies and their promoter groups", "Business Standard"),
        Headline("India's retail inflation eases to multi-month low in October", "Mint"),
        Headline("Foreign portfolio investors pull out money from Indian equities", "ET Markets"),
    ],
}


def build(name: str, cfg: dict, today: date, cal: TradingCalendar) -> tuple[MarketSnapshot, list[Headline]]:
    if name not in SCENARIOS:
        raise ValueError(f"Unknown scenario {name!r}. Choose from: {', '.join(SCENARIOS)}")
    pct, sector_pcts = _MOVES[name]
    as_of = cal.previous_trading_day(today)

    indices = []
    for k, item in enumerate(cfg["market"]["indices"]):
        p = pct * (1 + 0.12 * (k - 1))  # make the three cards differ a little
        if name == "stress" and item["name"] == "Sensex":
            close = 108765.43  # force a "1,08,765.43"-style long number
        else:
            close = _BASE.get(item["name"], 10000.0)
        indices.append(Quote(item["name"], item["ticker"], close, close / (1 + p / 100), as_of))

    sectors = []
    for item, sp in zip(cfg["market"]["sectors"], sector_pcts):
        close = _SECTOR_BASE.get(item["name"], 10000.0)
        sectors.append(Quote(item["name"], item["ticker"], close, close / (1 + sp / 100), as_of))

    # 5-day trend ending at Nifty's close, consistent with today's move.
    n = int(cfg["market"].get("trend_days", 5))
    days = [as_of]
    while len(days) < n:
        days.insert(0, cal.previous_trading_day(days[0]))
    shape = {"big_up": [-0.4, 0.3, -0.2, 0.1], "big_down": [0.5, 0.2, 0.6, -0.1],
             "flat": [0.2, -0.3, 0.1, -0.05]}.get(name, [0.6, -0.5, 0.9, -0.3])
    closes = [indices[0].close]
    closes.insert(0, indices[0].prev_close)
    for s in reversed(shape[: n - 2]):
        closes.insert(0, closes[0] / (1 + s / 100))
    trend = list(zip(days, closes[-n:]))

    headlines = [] if name == "rss_fail" else _HEADLINES.get(name, _HEADLINES["default"])
    extras = []
    for k, item in enumerate(cfg["market"].get("extras", [])):
        v = _EXTRA_BASE.get(item["name"], 100.0)
        move = (-pct * 4 if item.get("neutral") else pct * (0.3 + 0.2 * k)) if name != "stress" else 9.87 * (-1) ** k
        extras.append(Extra(item["name"], v, v / (1 + move / 100), int(item.get("decimals", 2)),
                            bool(item.get("neutral"))))
    snap = MarketSnapshot(as_of=as_of, indices=indices, sectors=sectors, trend=trend, extras=extras)
    return snap, list(headlines)


def default_scenario_date(name: str) -> date:
    """A sensible 'today' for each scenario."""
    if name == "holiday":
        return date(2026, 11, 25)  # Wednesday after the Tue 24 Nov Guru Nanak Jayanti holiday
    return date(2026, 11, 23) + timedelta(days=0)  # Monday -> reports Friday's close
