import json
from datetime import date, timedelta

from brief.compliance import screen
from brief.config import HOLIDAYS_PATH
from brief.main import closed_note
from brief.tips import choose_tip, load_tips, record_tip

REQUIRED_TOPICS = {"SIP", "Compounding", "Emergency fund", "Goal planning", "Insurance", "Diversification",
                   "Staying invested", "Tax awareness", "Avoid panic selling", "Starting early", "Inflation",
                   "Asset allocation"}


# ---------------- calendar ----------------
def test_weekends_and_holidays(cal):
    assert not cal.is_trading_day(date(2026, 11, 21))   # Saturday
    assert not cal.is_trading_day(date(2026, 11, 22))   # Sunday
    assert not cal.is_trading_day(date(2026, 11, 24))   # Guru Nanak Jayanti
    assert cal.is_trading_day(date(2026, 11, 23))
    assert cal.previous_trading_day(date(2026, 11, 23)) == date(2026, 11, 20)   # Monday -> Friday
    assert cal.previous_trading_day(date(2026, 11, 25)) == date(2026, 11, 23)   # skips the holiday


def test_closed_note_names_the_holiday(cal):
    note = closed_note(cal, date(2026, 11, 23), date(2026, 11, 25))
    assert note == "Markets were closed on Tue, 24 Nov (Guru Nanak Jayanti)"
    assert closed_note(cal, date(2026, 11, 20), date(2026, 11, 23)) is None     # Monday after a weekend: no note
    assert closed_note(cal, date(2026, 11, 20), date(2026, 11, 22)) == "Markets are closed today (weekend)"
    assert closed_note(cal, date(2026, 11, 23), date(2026, 11, 24)) == "Markets are closed today (Guru Nanak Jayanti)"


def test_holiday_file_is_valid(cal):
    raw = json.loads(HOLIDAYS_PATH.read_text())
    for year in ("2026", "2027"):
        for h in raw[year]["holidays"]:
            d = date.fromisoformat(h["date"])
            assert str(d.year) == year and d.weekday() < 5, h
    assert cal.year_status(2026) == "ok"
    assert cal.year_status(2027) == "provisional"
    assert cal.year_status(2030) == "missing"


# ---------------- tips ----------------
def test_tips_content_rules():
    tips = load_tips()
    assert len(tips) >= 60
    assert len({t.id for t in tips}) == len(tips)
    assert REQUIRED_TOPICS <= {t.topic for t in tips}
    for t in tips:
        assert len(t.text.split()) <= 25, (t.id, t.text)
        assert screen(t.text) == [], (t.id, screen(t.text), t.text)


def test_no_tip_repeats_within_60_trading_days(cal):
    tips = load_tips()
    state = {"history": []}
    d = date(2026, 1, 1)
    used = []
    while len(used) < 400:
        if cal.is_trading_day(d):
            tip = choose_tip(tips, state, d, 60)
            state = record_tip(state, tip, d)
            used.append(tip.id)
        d += timedelta(days=1)
    for i in range(len(used)):
        window = used[max(0, i - 59): i]
        assert used[i] not in window, f"tip {used[i]} repeated within 60 sends at position {i}"


def test_same_day_rerun_gives_same_tip():
    tips = load_tips()
    state = {"history": []}
    t1 = choose_tip(tips, state, date(2026, 11, 23))
    state = record_tip(state, t1, date(2026, 11, 23))
    assert choose_tip(tips, state, date(2026, 11, 23)).id == t1.id
    assert choose_tip(tips, state, date(2026, 11, 25)).id != t1.id


# ---------------- compliance screen ----------------
def test_screen_catches_violations():
    assert screen("Buy Reliance with a target of 3,000")
    assert screen("This fund gives guaranteed returns")
    assert screen("Invest in SBI Bluechip Fund today")
    assert screen("Earn 15% returns every year")
    assert screen("Your money will double in 5 years")
    assert screen("Past performance does not guarantee future results.") == []
