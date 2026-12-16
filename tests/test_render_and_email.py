from datetime import date

import pytest

import brief.main as main_mod
from brief import scenarios
from brief.market import MarketDataError
from brief.render import H, W, BriefContent, render_brief
from brief.summary import build_summary
from brief.tips import load_tips

LONGEST_TIPS = sorted(load_tips(), key=lambda t: len(t.text), reverse=True)[:8]


# ---------------- image ----------------
@pytest.mark.parametrize("name", scenarios.SCENARIOS)
def test_every_scenario_renders_cleanly(cfg, cal, name):
    today = scenarios.default_scenario_date(name)
    snap, headlines = scenarios.build(name, cfg, today, cal)
    c = BriefContent(today, snap, build_summary(snap, today), LONGEST_TIPS[0], headlines,
                     main_mod.closed_note(cal, snap.as_of, today))
    img, painter = render_brief(c, cfg)          # render_brief runs check_layout() internally
    assert img.size == (W, H)
    if name != "rss_fail":
        assert len(c.headlines) >= 2, "should keep at least 2 headlines"


@pytest.mark.parametrize("tip", LONGEST_TIPS, ids=lambda t: f"tip{t.id}")
def test_longest_tips_fit_with_worst_case_content(cfg, cal, tip):
    today = date(2026, 11, 23)
    snap, headlines = scenarios.build("stress", cfg, today, cal)
    c = BriefContent(today, snap, build_summary(snap, today), tip, headlines, "Markets were closed on Tue, 24 Nov (Guru Nanak Jayanti)")
    img, _ = render_brief(c, cfg)
    assert img.size == (W, H) and len(c.headlines) >= 2


# ---------------- email (local fake SMTP server) ----------------
def _patch_live_data(monkeypatch, cfg, cal, scenario="big_up"):
    def fake_fetch(_cfg, today, **_kw):
        return scenarios.build(scenario, cfg, today, cal)[0]
    monkeypatch.setattr(main_mod, "fetch_snapshot", fake_fetch)
    monkeypatch.setattr(main_mod, "fetch_headlines", lambda _cfg: scenarios.build(scenario, cfg, date(2026, 11, 23), cal)[1])
    saved = {}
    monkeypatch.setattr(main_mod, "save_state", lambda st: saved.update(st))
    monkeypatch.setattr(main_mod, "already_sent", lambda d: False)   # tests must not depend on the real history
    monkeypatch.setattr(main_mod, "load_state", lambda: {"history": []})
    return saved


def test_preview_goes_only_to_me_with_inline_and_attached_image(smtp_server, monkeypatch, cfg, cal):
    _patch_live_data(monkeypatch, cfg, cal)
    assert main_mod.main(["--preview", "--date", "2026-11-23"]) == 0
    assert len(smtp_server.messages) == 1
    m = smtp_server.messages[0]
    assert m["rcpt"] == ["me@example.com"]
    msg = m["msg"]
    assert msg["Subject"] == "[PREVIEW] 📊 Daily Market Brief – Monday, 23 Nov 2026"
    html_part = msg.get_body(("html",))
    html = html_part.get_content()
    assert ("Good evening!" in html or "Good morning!" in html) and "ready to forward" in html and 'src="cid:' in html
    cid = html.split('src="cid:')[1].split('"')[0]
    parts = list(msg.walk())
    inline = [p for p in parts if p.get("Content-ID") == f"<{cid}>"]
    attached = [p for p in parts if p.get_content_disposition() == "attachment"]
    assert inline and inline[0].get_content_type() == "image/png"
    assert attached and attached[0].get_filename().endswith(".png")
    assert len(attached[0].get_content()) > 50_000
    assert "Nifty 50 closed at" in msg.get_body(("plain",)).get_content()


def test_real_send_to_dad_cc_me_and_records_tip(smtp_server, monkeypatch, cfg, cal):
    saved = _patch_live_data(monkeypatch, cfg, cal)
    assert main_mod.main(["--date", "2026-11-23"]) == 0
    brief_msgs = [m for m in smtp_server.messages if "Daily Market Brief" in m["msg"]["Subject"]]
    assert len(brief_msgs) == 1
    m = brief_msgs[0]
    assert set(m["rcpt"]) == {"dad@example.com", "me@example.com"}
    assert m["msg"]["To"] == "dad@example.com" and m["msg"]["Cc"] == "me@example.com"
    assert saved["history"][-1]["date"] == "2026-11-23"


def _trading_days_only(monkeypatch, cfg):
    monkeypatch.setattr(main_mod, "load_config", lambda: {**cfg, "schedule": {**cfg["schedule"], "send_every_day": False}})


def test_every_day_mode_sends_on_weekends_and_holidays(smtp_server, monkeypatch, cfg, cal):
    _patch_live_data(monkeypatch, cfg, cal)
    monkeypatch.setattr(main_mod, "load_config", lambda: {**cfg, "schedule": {**cfg["schedule"], "send_every_day": True}})
    assert main_mod.main(["--date", "2026-11-28"]) == 0      # Saturday -> Weekly Wrap
    assert main_mod.main(["--date", "2026-11-24"]) == 0      # Guru Nanak Jayanti (weekday holiday) -> daily brief
    subjects = [m["msg"]["Subject"] for m in smtp_server.messages]
    assert any("Weekly Wrap – Saturday, 28 Nov 2026" in s for s in subjects), subjects
    assert any("Daily Market Brief – Tuesday, 24 Nov 2026" in s for s in subjects), subjects


def test_holiday_real_run_sends_nothing(smtp_server, monkeypatch, cfg, cal):
    _patch_live_data(monkeypatch, cfg, cal)
    _trading_days_only(monkeypatch, cfg)
    assert main_mod.main(["--date", "2026-11-24"]) == 0      # Guru Nanak Jayanti
    assert main_mod.main(["--date", "2026-11-28"]) == 0      # Saturday
    assert smtp_server.messages == []


def test_data_failure_alerts_me_not_dad(smtp_server, monkeypatch, cfg, cal):
    monkeypatch.setattr(main_mod, "already_sent", lambda d: False)
    def boom(_cfg, _today, **_kw):
        raise MarketDataError("Market data failed after 3 attempts. Last error: Yahoo down")
    monkeypatch.setattr(main_mod, "fetch_snapshot", boom)
    saved = {}
    monkeypatch.setattr(main_mod, "save_state", lambda st: saved.update(st))
    assert main_mod.main(["--date", "2026-11-23"]) == 1
    assert len(smtp_server.messages) == 1
    m = smtp_server.messages[0]
    assert m["rcpt"] == ["me@example.com"]
    assert "NOT sent" in m["msg"]["Subject"]
    assert "Yahoo down" in m["msg"].get_content()
    assert not saved, "tip history must not advance when nothing was sent"


# ---------------- build mode (email prepared for the Gmail connector) ----------------
def test_build_mode_writes_outbox_and_mark_sent_records_tip(monkeypatch, cfg, cal):
    import json
    saved = _patch_live_data(monkeypatch, cfg, cal)
    assert main_mod.main(["--build", "--date", "2026-11-23"]) == 0
    box = json.loads(main_mod.outbox_path(date(2026, 11, 23)).read_text())
    assert box["status"] == "send"
    assert box["subject"] == "📊 Daily Market Brief – Monday, 23 Nov 2026"
    assert 'src="cid:att0"' in box["html"] and box["caption"] in box["plain"]
    assert box["image"].endswith(".png") and len(box["image_sha256"]) == 64
    assert not saved, "build must not record the tip – only --mark-sent does"
    monkeypatch.setattr(main_mod, "save_state", lambda st: saved.update(st))
    assert main_mod.main(["--mark-sent", "2026-11-23"]) == 0
    assert saved["history"][-1] == {"date": "2026-11-23", "tip_id": box["tip_id"]}


def test_build_mode_on_holiday_and_failure(monkeypatch, cfg, cal):
    import json
    _trading_days_only(monkeypatch, cfg)
    assert main_mod.main(["--build", "--date", "2026-11-24"]) == 0
    assert json.loads(main_mod.outbox_path(date(2026, 11, 24)).read_text())["status"] == "skip"

    def boom(_cfg, _today, **_kw):
        raise MarketDataError("Yahoo down")
    monkeypatch.setattr(main_mod, "fetch_snapshot", boom)
    assert main_mod.main(["--build", "--date", "2026-11-25"]) == 1
    box = json.loads(main_mod.outbox_path(date(2026, 11, 25)).read_text())
    assert box["status"] == "error" and "Yahoo down" in box["reason"]


def test_real_send_never_sends_the_same_day_twice(smtp_server, monkeypatch, cfg, cal):
    _patch_live_data(monkeypatch, cfg, cal)
    monkeypatch.setattr(main_mod, "already_sent", lambda d: d == date(2026, 11, 23))
    assert main_mod.main(["--date", "2026-11-23"]) == 0
    assert smtp_server.messages == []


def test_quiet_fail_sends_no_alert(smtp_server, monkeypatch, cfg, cal):
    def boom(_cfg, _today, **_kw):
        raise MarketDataError("close not published yet")
    monkeypatch.setattr(main_mod, "fetch_snapshot", boom)
    monkeypatch.setattr(main_mod, "already_sent", lambda d: False)
    assert main_mod.main(["--date", "2026-11-23", "--quiet-fail"]) == 0
    assert smtp_server.messages == []


def test_late_github_run_at_3am_sends_nothing(smtp_server, monkeypatch, cfg, cal):
    from datetime import datetime
    from brief.trading_calendar import IST
    _patch_live_data(monkeypatch, cfg, cal)
    monkeypatch.setattr(main_mod, "already_sent", lambda d: False)
    monkeypatch.setattr(main_mod, "now_ist", lambda: datetime(2026, 11, 26, 3, 0, tzinfo=IST))
    assert main_mod.main([]) == 0
    assert main_mod.main(["--build"]) == 0
    assert smtp_server.messages == []
    import json
    assert json.loads((main_mod.OUTPUT_DIR / "outbox_latest.json").read_text())["status"] == "skip"


def test_run_inside_window_sends_todays_edition(smtp_server, monkeypatch, cfg, cal):
    from datetime import datetime
    from brief.trading_calendar import IST
    _patch_live_data(monkeypatch, cfg, cal)
    monkeypatch.setattr(main_mod, "already_sent", lambda d: False)
    monkeypatch.setattr(main_mod, "now_ist", lambda: datetime(2026, 11, 26, 16, 5, tzinfo=IST))
    assert main_mod.main([]) == 0
    subj = [m["msg"]["Subject"] for m in smtp_server.messages]
    assert any("Thursday, 26 Nov 2026" in s for s in subj), subj


# ---------------- weekend editions ----------------
def test_sunday_sends_the_money_lesson(smtp_server, monkeypatch, cfg, cal):
    saved = _patch_live_data(monkeypatch, cfg, cal)
    monkeypatch.setattr(main_mod, "load_config", lambda: {**cfg, "schedule": {**cfg["schedule"], "send_every_day": True}})
    assert main_mod.main(["--date", "2026-12-06"]) == 0      # first Sunday -> lesson 1
    msg = [m["msg"] for m in smtp_server.messages][0]
    assert msg["Subject"] == "📘 Sunday Money Lesson – Sunday, 06 Dec 2026"
    assert "Sunday Money Lesson" in msg.get_body(("html",)).get_content()
    assert saved["history"][-1] == {"date": "2026-12-06", "tip_id": None, "kind": "lesson"}


def test_every_lesson_fits_and_is_compliant(cfg):
    from brief.compliance import screen
    from brief.lesson import lesson_for, load_lessons, render_lesson
    lessons, start = load_lessons()
    assert len(lessons) >= 26 and start.weekday() == 6
    for les in lessons:
        for t in [les.title, les.intro, les.example, *les.points]:
            assert screen(t) == [], (les.id, t)
        img = render_lesson(cfg, les, lessons[0], les.id, start)   # raises if anything overflows
        assert img.size == (W, H)
    from datetime import timedelta
    assert lesson_for(start, lessons, start)[0].id == 1
    assert lesson_for(start + timedelta(days=7), lessons, start)[0].id == 2
    assert lesson_for(start + timedelta(days=7 * len(lessons)), lessons, start)[0].id == 1


def test_weekly_wrap_renders_cleanly(cfg, cal):
    for name in scenarios.SCENARIOS:
        today = date(2026, 11, 28)
        snap, headlines = scenarios.build(name, cfg, today, cal)
        snap.period = "week"
        c = BriefContent(today, snap, build_summary(snap, today), LONGEST_TIPS[0], headlines, None, edition="weekly")
        img, _ = render_brief(c, cfg)
        assert img.size == (W, H)


def test_tip_rotation_skips_lesson_days():
    from brief.tips import choose_tip, record_tip
    tips = load_tips()
    st = {"history": []}
    t1 = choose_tip(tips, st, date(2026, 12, 5))
    st = record_tip(st, t1, date(2026, 12, 5), kind="weekly")
    st = record_tip(st, None, date(2026, 12, 6), kind="lesson")
    t2 = choose_tip(tips, st, date(2026, 12, 7))
    assert t2.id != t1.id and t2.id == tips[tips.index(t1) + 1].id
