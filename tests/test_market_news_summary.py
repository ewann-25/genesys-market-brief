import time
from datetime import date

import pandas as pd
import pytest

from brief import summary as S
from brief.compliance import screen
from brief.market import MarketDataError, fetch_snapshot
from brief.news import fetch_headlines, is_compliant, select_headlines, shorten

TODAY = date(2026, 11, 23)
DAYS = pd.to_datetime(["2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20"]).tz_localize("Asia/Kolkata")


def fake_history(overrides=None):
    overrides = overrides or {}

    def fn(ticker):
        if ticker in overrides:
            o = overrides[ticker]
            if isinstance(o, Exception):
                raise o
            return o
        return pd.DataFrame({"Close": [100.0, 101.0, 102.0, 101.5, 103.0]}, index=DAYS)
    return fn


@pytest.fixture
def fast_cfg(cfg):
    c = {**cfg, "market": {**cfg["market"], "retry_delay_seconds": 0}}
    return c


# ---------------- market ----------------
def test_snapshot_happy_path(fast_cfg):
    snap = fetch_snapshot(fast_cfg, TODAY, fake_history())
    assert snap.as_of == date(2026, 11, 20)
    assert len(snap.indices) == 5 and len(snap.sectors) == 6 and len(snap.trend) == 5
    assert [q.name for q in snap.indices][3:] == ["Midcap 150", "Smallcap 250"]
    assert len(snap.extras) == 5 and snap.extras[0].name == "India VIX" and snap.extras[0].neutral
    assert snap.nifty.pct == pytest.approx((103 / 101.5 - 1) * 100)


def test_live_bar_for_today_is_ignored(fast_cfg):
    idx = DAYS.append(pd.to_datetime(["2026-11-23"]).tz_localize("Asia/Kolkata"))
    df = pd.DataFrame({"Close": [100, 101, 102, 101.5, 103, 150]}, index=idx)
    snap = fetch_snapshot(fast_cfg, TODAY, fake_history({"^NSEI": df}))
    assert snap.as_of == date(2026, 11, 20) and snap.nifty.close == 103


@pytest.mark.parametrize("bad", [
    pd.DataFrame({"Close": [0.0, 0.0, 0.0, 0.0, 0.0]}, index=DAYS),                   # zeros
    pd.DataFrame({"Close": [float("nan")] * 5}, index=DAYS),                          # NaNs
    pd.DataFrame({"Close": []}),                                                      # empty
    ConnectionError("Yahoo down"),                                                     # network
])
def test_bad_main_index_raises_after_retries(fast_cfg, bad):
    with pytest.raises(MarketDataError):
        fetch_snapshot(fast_cfg, TODAY, fake_history({"^BSESN": bad}))


def test_implausible_move_rejected(fast_cfg):
    df = pd.DataFrame({"Close": [100, 101, 102, 101.5, 160]}, index=DAYS)
    with pytest.raises(MarketDataError):
        fetch_snapshot(fast_cfg, TODAY, fake_history({"^NSEBANK": df}))


def test_index_dates_out_of_sync_rejected(fast_cfg):
    df = pd.DataFrame({"Close": [100, 101, 102, 101.5]}, index=DAYS[:4])
    with pytest.raises(MarketDataError):
        fetch_snapshot(fast_cfg, TODAY, fake_history({"^BSESN": df}))


def test_one_missing_sector_is_dropped_but_too_many_fail(fast_cfg):
    snap = fetch_snapshot(fast_cfg, TODAY, fake_history({"^CNXIT": ConnectionError("x")}))
    assert len(snap.sectors) == 5 and snap.warnings
    many = {t: ConnectionError("x") for t in ("^CNXIT", "^CNXPHARMA", "^CNXAUTO")}
    with pytest.raises(MarketDataError):
        fetch_snapshot(fast_cfg, TODAY, fake_history(many))


# ---------------- news ----------------
@pytest.mark.parametrize("title", [
    "Stocks to buy: HSBC lists 19 Indian stocks, check target prices",
    "Nifty eyes 26,200 as rally strengthens; 6 sectors signal outperformance",
    "5 penny stocks plunge up to 68% in six months. Do you own any?",
    "InvIT IPO rush gathers pace; 4-5 trusts likely to go public",
    "FPI, crude oil, global trends to steer markets in holiday-shortened week",
    "NSE shares jump 3% to fresh high",
    "Sensex jumps 990 points to cross 83,000",
])
def test_compliance_filter_rejects(title):
    assert not is_compliant(title)


@pytest.mark.parametrize("title", [
    "RBI keeps repo rate unchanged, retains neutral stance",
    "Rupee rises past 93/USD, hits 7-month high on FPI inflows",
    "Sebi proposes limiting tenure of exchange chief executives",
])
def test_compliance_filter_allows_factual_macro(title):
    assert is_compliant(title)


def test_shorten():
    assert shorten("Stock market holiday next week: NSE, BSE to remain closed for Guru Nanak Jayanti on this day – Check details") \
        == "NSE, BSE to remain closed for Guru Nanak Jayanti"
    assert shorten("Rupee rises past 93/USD, hits 7-month high on FPI inflows, softer oil") \
        == "Rupee rises past 93 per dollar, hits 7-month high"
    for t in ("A " * 30, "Sebi proposes limiting tenure of chief executives, independent directors of stock exchanges"):
        out = shorten(t)
        assert out is None or len(out.split()) <= 11


def test_select_headlines_filters_age_and_limits(cfg):
    now = time.time()
    fresh = time.gmtime(now - 3600)
    old = time.gmtime(now - 3 * 86400)
    entries = {
        "A": [{"title": "RBI keeps repo rate unchanged, retains neutral stance", "published_parsed": fresh},
              {"title": "Rupee strengthens against dollar on steady inflows", "published_parsed": old}],
        "B": [{"title": "Foreign investors turn net buyers for third straight session in India", "published_parsed": fresh},
              {"title": "Stocks to buy now for big gains", "published_parsed": fresh}],
        "C": [{"title": "SEBI tightens rules for algo trading platforms", "published_parsed": fresh},
              {"title": "India's GDP growth beats estimates in September quarter", "published_parsed": fresh}],
    }
    got = select_headlines(entries, cfg, now)
    assert 1 <= len(got) <= 3
    assert all(len(h.text.split()) <= 11 for h in got)
    assert not any("Rupee" in h.text for h in got)           # too old
    assert not any("stocks to buy" in h.text.lower() for h in got)     # compliance


def test_rss_failure_is_graceful(cfg):
    assert fetch_headlines(cfg, simulate_failure=True) == []
    broken = {**cfg, "news": {**cfg["news"], "feeds": [{"source": "X", "url": "http://127.0.0.1:9/nope"}]}}
    assert fetch_headlines(broken) == []


# ---------------- summary & caption ----------------
@pytest.mark.parametrize("pct,case", [(2.5, "very_strong_up"), (1.2, "strong_up"), (0.5, "mild_up"), (0.05, "flat"),
                                      (-0.05, "flat"), (-0.5, "mild_down"), (-1.5, "strong_down"), (-3, "very_strong_down")])
def test_classify(pct, case):
    assert S.classify(pct) == case


def test_all_templates_are_compliant():
    for t in [x for v in S.OPENERS.values() for x in v] + S.SECTOR_MIXED + S.SECTOR_ALL_UP + S.SECTOR_ALL_DOWN:
        assert screen(t) == [], t


def test_summary_mentions_best_and_worst_and_varies(fast_cfg):
    snap = fetch_snapshot(fast_cfg, TODAY, fake_history({
        "^CNXMETAL": pd.DataFrame({"Close": [100, 101, 102, 100, 104]}, index=DAYS),
        "^CNXIT": pd.DataFrame({"Close": [100, 101, 102, 100, 97]}, index=DAYS),
    }))
    s1 = S.build_summary(snap, date(2026, 11, 23))
    assert "metal stocks" in s1 and "IT stocks" in s1
    assert S.build_summary(snap, date(2026, 11, 23)) == s1              # deterministic per day
    assert len({S.build_summary(snap, date(2026, 11, d)) for d in range(1, 29)}) > 3   # varies across days
    cap = S.build_caption(snap, date(2026, 11, 23), "Genesys Ventures LLP")
    assert len(cap.split()) < 40


def test_indian_number_format():
    assert S.fmt_inr_number(108765.43) == "1,08,765.43"
    assert S.fmt_inr_number(25800.6) == "25,800.60"
    assert S.fmt_inr_number(938.9) == "938.90"
    assert S.fmt_change(-1399.09) == "−1,399.09"


# ---------------- evening edition ----------------
def test_evening_edition_uses_todays_close(fast_cfg):
    idx = DAYS.append(pd.to_datetime(["2026-11-23"]).tz_localize("Asia/Kolkata"))
    df = pd.DataFrame({"Close": [100, 101, 102, 101.5, 103, 104.5]}, index=idx)
    snap = fetch_snapshot(fast_cfg, TODAY, fake_history({t: df for t in [
        "^NSEI", "^BSESN", "^NSEBANK", "^CNXIT", "^CNXPHARMA", "^CNXAUTO", "^CNXFMCG", "^CNXMETAL", "^CNXREALTY"]}),
        include_today=True, expect_as_of=TODAY)
    assert snap.as_of == TODAY and snap.nifty.close == 104.5 and snap.nifty.prev_close == 103


def test_evening_edition_retries_then_fails_if_todays_close_missing(fast_cfg):
    with pytest.raises(MarketDataError, match="not published yet"):
        fetch_snapshot(fast_cfg, TODAY, fake_history(), include_today=True, expect_as_of=TODAY)


# ---------------- Dad's Dec 2026 choices: optional cards, strip, weekly wrap ----------------
def test_optional_midcap_smallcap_can_fail_without_stopping_the_brief(fast_cfg):
    snap = fetch_snapshot(fast_cfg, TODAY, fake_history({"NIFTYSMLCAP250.NS": ConnectionError("x"),
                                                         "NIFTYMIDCAP150.NS": pd.DataFrame({"Close": []})}))
    assert [q.name for q in snap.indices] == ["Nifty 50", "Sensex", "Bank Nifty"]
    assert snap.warnings


def test_strip_hidden_when_fewer_than_three_tiles_load(fast_cfg):
    bad = {t: ConnectionError("x") for t in ("^INDIAVIX", "INR=X", "GC=F")}
    snap = fetch_snapshot(fast_cfg, TODAY, fake_history(bad))
    assert snap.extras == []
    one_bad = fetch_snapshot(fast_cfg, TODAY, fake_history({"GC=F": ConnectionError("x")}))
    assert [e.name for e in one_bad.extras] == ["India VIX", "USD / INR", "Brent $", "US S&P 500"]


def test_weekly_snapshot_compares_with_last_weeks_close(fast_cfg):
    days = pd.to_datetime(["2026-11-13", "2026-11-16", "2026-11-17", "2026-11-18", "2026-11-19",
                           "2026-11-20"]).tz_localize("Asia/Kolkata")
    df = pd.DataFrame({"Close": [100.0, 101, 102, 103, 104, 110]}, index=days)
    snap = fetch_snapshot(fast_cfg, date(2026, 11, 21), fake_history({t: df for t in [
        "^NSEI", "^BSESN", "^NSEBANK", "^CNXIT", "^CNXPHARMA", "^CNXAUTO", "^CNXFMCG", "^CNXMETAL", "^CNXREALTY"]}),
        period="week")
    assert snap.period == "week" and snap.as_of == date(2026, 11, 20)
    assert snap.nifty.prev_close == 100.0 and snap.nifty.pct == pytest.approx(10.0)   # vs Fri 13 Nov
    assert [d.isoformat() for d, _ in snap.trend] == ["2026-11-13", "2026-11-16", "2026-11-17", "2026-11-18",
                                                      "2026-11-19", "2026-11-20"]


def test_weekly_templates_compliant_and_used(fast_cfg):
    for t in [x for v in S.WEEKLY_OPENERS.values() for x in v]:
        assert screen(t) == [], t
        assert "week" in t.lower()
    snap = fetch_snapshot(fast_cfg, TODAY, fake_history())
    snap.period = "week"
    assert "week" in S.build_summary(snap, date(2026, 11, 21)).lower()
    assert len(S.build_weekly_caption(snap, date(2026, 11, 21), "Genesys Ventures LLP").split()) < 40


def test_fill_daily_gaps_uses_last_hourly_close_for_missing_day():
    import pandas as pd
    from brief.market import fill_daily_gaps

    tz = "Asia/Kolkata"
    daily = pd.DataFrame({"Close": [100.0, 103.0]},
                         index=pd.DatetimeIndex([pd.Timestamp("2026-12-14", tz=tz), pd.Timestamp("2026-12-16", tz=tz)]))
    hourly = pd.DataFrame({"Close": [101.0, 102.0, 104.0]},
                          index=pd.DatetimeIndex([pd.Timestamp("2026-12-15 10:15", tz=tz),
                                                  pd.Timestamp("2026-12-15 15:15", tz=tz),
                                                  pd.Timestamp("2026-12-17 10:15", tz=tz)]))
    out = fill_daily_gaps(daily, hourly, "^NSEI")
    closes = {ts.date().isoformat(): c for ts, c in out["Close"].items()}
    assert closes == {"2026-12-14": 100.0, "2026-12-15": 102.0, "2026-12-16": 103.0}  # 17th not added


def test_fill_daily_gaps_noop_when_nothing_missing():
    import pandas as pd
    from brief.market import fill_daily_gaps

    daily = pd.DataFrame({"Close": [1.0, 2.0]}, index=pd.to_datetime(["2026-12-14", "2026-12-15"]))
    assert fill_daily_gaps(daily, daily, "x") is daily
