"""Daily Market Brief – entry point.

Usage
  python -m brief                     real run: email Dad (CC you). Skips weekends/NSE holidays.
  python -m brief --test              live data -> output/ PNG only, no email
  python -m brief --preview           live data -> email only YOU
  python -m brief --test --scenario big_down          fake data edge case (see brief/scenarios.py)
  python -m brief --test --date 2026-11-25            pretend today is a given date
  python -m brief --force             real run even on a weekend/holiday
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import traceback
from datetime import date, datetime, time, timedelta

from brief import scenarios
from brief.compliance import screen
from brief.config import OUTPUT_DIR, Secrets, load_config, placeholder_fields
from brief.mailer import brief_bodies, build_alert_email, build_brief_email, send
from brief.market import MarketDataError, fetch_snapshot
from brief.news import fetch_headlines
from brief.render import BriefContent, render_brief, save_png
from brief.lesson import load_lessons, lesson_for, render_lesson
from brief.summary import build_caption, build_lesson_caption, build_summary, build_weekly_caption
from brief.tips import choose_tip, load_state, load_tips, record_tip, save_state
from brief.trading_calendar import TradingCalendar, now_ist

log = logging.getLogger("brief")

MAX_STALE_TRADING_DAYS = 2   # data older than this many trading days => alert instead of send


def setup_logging(day: date) -> None:
    (OUTPUT_DIR / "logs").mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    for h in (logging.StreamHandler(sys.stdout),
              logging.FileHandler(OUTPUT_DIR / "logs" / f"run_{day.isoformat()}.log", encoding="utf-8")):
        h.setFormatter(fmt)
        root.addHandler(h)
    for noisy in ("yfinance", "urllib3", "matplotlib", "PIL", "peewee"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Genesys Ventures – Daily Market Brief")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--test", action="store_true", help="generate the image locally only (no email)")
    g.add_argument("--preview", action="store_true", help="send the email only to MY_EMAIL")
    g.add_argument("--build", action="store_true",
                   help="prepare today's email (image + text) in output/outbox_<date>.json for sending through a "
                        "connected Gmail account; sends nothing itself")
    g.add_argument("--mark-sent", type=date.fromisoformat, metavar="YYYY-MM-DD",
                   help="after an outbox email was sent, record that day's tip so it isn't repeated")
    ap.add_argument("--scenario", choices=scenarios.SCENARIOS, help="use fake data for an edge case (test/preview only)")
    ap.add_argument("--date", type=date.fromisoformat, help="pretend today is YYYY-MM-DD")
    ap.add_argument("--force", action="store_true", help="run even on a weekend / NSE holiday")
    ap.add_argument("--edition", choices=("daily", "weekly", "lesson"),
                    help="force an edition (default: Mon–Fri daily, Sat weekly, Sun lesson)")
    ap.add_argument("--quiet-fail", action="store_true",
                    help="on failure, log it and exit 0 without an alert email (a later scheduled slot retries)")
    return ap.parse_args(argv)


def closed_note(cal: TradingCalendar, as_of: date, today: date) -> str | None:
    """Explains closures, e.g. 'Markets were closed on Tue, 24 Nov (Guru Nanak Jayanti)' when a holiday sits
    between the data day and today, or 'Markets are closed today (weekend)' on a non-trading day."""
    if not cal.is_trading_day(today):
        return f"Markets are closed today ({cal.holiday_name(today) or 'weekend'})"
    hols = cal.weekday_holidays_between(as_of, today)
    if not hols:
        return None
    parts = [f"{d.strftime('%a')}, {d.day} {d.strftime('%b')} ({name})" for d, name in hols]
    return "Markets were closed on " + " and ".join(parts)


def housekeeping_notes(cfg: dict, cal: TradingCalendar, today: date) -> list[str]:
    notes = []
    status = cal.year_status(today.year)
    if status == "missing":
        notes.append(f"holidays.json has no {today.year} list – weekends are still skipped but NSE holidays are not.")
    elif status == "provisional":
        notes.append(f"holidays.json: the {today.year} list is provisional. Replace it with NSE's official list.")
    if today.month == 12 and cal.year_status(today.year + 1) != "ok":
        notes.append(f"Reminder: add/confirm NSE's {today.year + 1} holidays in holidays.json (NSE publishes them in December).")
    ph = placeholder_fields(cfg)
    if ph:
        notes.append(f"config.yaml still has placeholder {' & '.join(ph)} – it appears in the image footer.")
    return notes


def pick_edition(cfg: dict, day: date) -> str:
    """Saturday = Weekly Wrap, Sunday = Money Lesson (when weekend editions are on); otherwise the daily brief."""
    sched = cfg.get("schedule", {})
    if sched.get("weekend_editions") and sched.get("send_every_day"):
        return {5: "weekly", 6: "lesson"}.get(day.weekday(), "daily")
    return "daily"


def outbox_path(day: date):
    return OUTPUT_DIR / f"outbox_{day.isoformat()}.json"


def write_outbox(day: date, **fields) -> None:
    """Writes output/outbox_<date>.json and a copy at output/outbox_latest.json (what the scheduled task reads)."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"date": day.isoformat(), **fields}, indent=2, ensure_ascii=False)
    outbox_path(day).write_text(text, encoding="utf-8")
    (OUTPUT_DIR / "outbox_latest.json").write_text(text, encoding="utf-8")


def already_sent(day: date) -> bool:
    return any(h.get("date") == day.isoformat() for h in load_state().get("history", []))


def mark_sent(day: date) -> int:
    box = json.loads(outbox_path(day).read_text(encoding="utf-8"))
    if box.get("status") != "send":
        print(f"Outbox for {day} has status {box.get('status')!r} – nothing to record.")
        return 1
    tips = {t.id: t for t in load_tips()}
    save_state(record_tip(load_state(), tips.get(box.get("tip_id")), day, kind=box.get("kind", "daily")))
    print(f"Recorded {box.get('kind', 'daily')} edition (tip #{box.get('tip_id')}) as sent on {day}.")
    return 0


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.mark_sent:
        return mark_sent(args.mark_sent)
    mode = "test" if args.test else "preview" if args.preview else "build" if args.build else "send"
    cfg = load_config()
    sched = cfg.get("schedule", {})
    evening = sched.get("edition", "morning") == "evening"
    now = now_ist()
    today = args.date or (scenarios.default_scenario_date(args.scenario) if args.scenario and not args.date else now.date())
    shifted = False
    if evening and not args.date and not args.scenario:
        hh, mm = (int(x) for x in str(sched.get("close_ready_time", "15:45")).split(":"))
        before_close = now.time() < time(hh, mm)
        if before_close and mode in ("send", "build") and not args.force:
            # Sending window is 3:45 PM – midnight IST. GitHub sometimes starts scheduled runs hours late;
            # a run landing at, say, 3 AM must NOT email Dad – it does nothing instead.
            setup_logging(today)
            log.info("Outside the sending window (%s – midnight IST); it is %s IST. Nothing sent.",
                     f"{hh:02d}:{mm:02d}", now.strftime("%H:%M"))
            if mode == "build":
                write_outbox(today, status="skip", reason="Outside the sending window")
            return 0
        if before_close and TradingCalendar().is_trading_day(today):
            # Test/preview runs during the day: show the newest complete edition (yesterday's).
            today -= timedelta(days=1)
            shifted = True
    setup_logging(today)
    edition = args.edition or pick_edition(cfg, today)
    log.info("=== Daily Market Brief | mode=%s | %s %s edition | date=%s%s ===", mode,
             "evening" if evening else "morning", edition, today.isoformat(),
             f" | scenario={args.scenario}" if args.scenario else "")
    if shifted:
        log.info("Today's market close isn't final yet – preparing the edition for %s instead.", today)
    cal = TradingCalendar()
    secrets = Secrets.from_env()

    if args.scenario and mode == "send":
        log.error("--scenario uses fake data and can only be combined with --test or --preview.")
        return 2
    if mode == "build":
        outbox_path(today).unlink(missing_ok=True)   # never leave a stale outbox behind
        (OUTPUT_DIR / "outbox_latest.json").unlink(missing_ok=True)
        if already_sent(today) and not args.force:
            log.info("The brief for %s was already sent – nothing to do.", today)
            write_outbox(today, status="skip", reason=f"Already sent for {today}")
            return 0
    if mode == "send" and already_sent(today) and not args.force:
        log.info("The brief for %s was already sent – nothing to do.", today)
        return 0
    if mode in ("send", "preview"):
        missing = secrets.missing("GMAIL_ADDRESS", "GMAIL_APP_PASSWORD", *(["DAD_EMAIL"] if mode == "send" else []))
        if mode == "preview" and not (secrets.my_email or secrets.gmail_address):
            missing.append("MY_EMAIL")
        if missing:
            log.error("Missing secrets: %s – add them in GitHub > Settings > Secrets (or a local .env).",
                      ", ".join(missing))
            return 2

    # 1) Is today a trading day?
    if not cal.is_trading_day(today):
        reason = cal.holiday_name(today) or today.strftime("%A")
        every_day = bool(cfg.get("schedule", {}).get("send_every_day", False))
        if mode in ("send", "build") and not args.force and not every_day:
            log.info("Today (%s) is not a trading day: %s. Nothing to send.", today, reason)
            if mode == "build":
                write_outbox(today, status="skip", reason=f"Not a trading day: {reason}")
            return 0
        log.info("Today is not a trading day (%s) – continuing because mode=%s%s.", reason, mode,
                 " + --force" if args.force else "")

    notes = housekeeping_notes(cfg, cal, today)
    state = load_state()
    for n in notes:
        log.warning("Housekeeping: %s", n)

    try:
        firm = cfg["firm"]["name"]
        greeting = "Good evening!" if evening else "Good morning!"
        tip = None
        suffix = f"_{args.scenario}" if args.scenario else ""
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

        if edition == "lesson":
            # ---- Sunday Money Lesson: no market data needed ----
            lessons, start = load_lessons()
            lesson, nxt, number = lesson_for(today, lessons, start)
            for text in [lesson.title, lesson.intro, lesson.example, *lesson.points]:
                if screen(text):
                    raise RuntimeError(f"Compliance screen failed for lesson {lesson.id}: {screen(text)} – {text!r}")
            img = render_lesson(cfg, lesson, nxt, number, today)
            img_path = OUTPUT_DIR / f"lesson_{today.isoformat()}{suffix}.png"
            caption = build_lesson_caption(lesson.title, firm)
            subject = f"📘 Sunday Money Lesson – {today.strftime('%A, %d %b %Y')}"
            intro = "Today's Sunday Money Lesson is attached and ready to forward."
            log.info("Lesson %d (#%d): %s", number, lesson.id, lesson.title)
        else:
            # ---- Daily brief / Saturday Weekly Wrap ----
            weekly = edition == "weekly"
            period = "week" if weekly else "day"
            if args.scenario:
                snap, headlines = scenarios.build(args.scenario, cfg, today, cal)
                snap.period = period
                log.info("Using FAKE data for scenario '%s' (as of %s)", args.scenario, snap.as_of)
            else:
                # Evening edition on a trading day: the data MUST be today's close (retries until Yahoo has it).
                must_be = today if (evening and cal.is_trading_day(today)) else None
                snap = fetch_snapshot(cfg, today, include_today=evening, expect_as_of=must_be, period=period)
                expected = must_be or cal.previous_trading_day(today)
                if snap.as_of < expected:
                    lag, d = 0, expected
                    while d > snap.as_of:
                        d = cal.previous_trading_day(d)
                        lag += 1
                    if lag > MAX_STALE_TRADING_DAYS:
                        raise MarketDataError(f"Latest data is from {snap.as_of}, expected {expected} – data looks stale")
                    log.warning("Latest data is from %s (expected %s) – using it and labelling the date.",
                                snap.as_of, expected)
                    notes.append(f"Yahoo's latest close was {snap.as_of}, not {expected} "
                                 "(unscheduled closure or data delay).")
                headlines = fetch_headlines(cfg)
            notes.extend(snap.warnings)

            summary = build_summary(snap, today)
            tip = choose_tip(load_tips(), state, today, int(cfg["tips"].get("no_repeat_window", 60)))
            for label, text in [("summary", summary), ("tip", tip.text)]:
                issues = screen(text)
                if issues:
                    raise RuntimeError(f"Compliance screen failed for {label}: {issues} – {text!r}")
            headlines = [h for h in headlines if not screen(h.text)]
            log.info("Summary: %s", summary)
            log.info("Tip #%d (%s): %s", tip.id, tip.topic, tip.text)

            content = BriefContent(brief_date=today, snapshot=snap, summary=summary, tip=tip, headlines=headlines,
                                   closed_note=None if weekly else closed_note(cal, snap.as_of, today),
                                   edition=edition)
            img, _ = render_brief(content, cfg)
            img_path = OUTPUT_DIR / f"{'weekly' if weekly else 'brief'}_{today.isoformat()}{suffix}.png"
            if weekly:
                caption = build_weekly_caption(snap, today, firm)
                subject = f"📊 Weekly Wrap – {today.strftime('%A, %d %b %Y')}"
                intro = "This week's Weekly Wrap is attached and ready to forward."
            else:
                caption = build_caption(snap, today, firm)
                subject = f"{cfg['email']['subject_prefix']} – {today.strftime('%A, %d %b %Y')}"
                intro = "Today's brief is attached and ready to forward."

        save_png(img, img_path)
        (OUTPUT_DIR / f"caption_{today.isoformat()}{suffix}.txt").write_text(caption + "\n", encoding="utf-8")
        log.info("Image saved: %s", img_path)
        log.info("Caption (%d words): %s", len(caption.split()), caption)

        if mode == "test":
            log.info("Test mode – no email sent.")
            return 0

        if mode == "build":
            # Inline image = attachment #0 ("cid:att0" in Gmail-connector terms); attachment #1 is the download copy.
            plain, html_body = brief_bodies("cid:att0", caption, firm, greeting=greeting, intro=intro)
            write_outbox(today, status="send", subject=subject, html=html_body, plain=plain, caption=caption,
                         image=str(img_path.resolve()), image_sha256=hashlib.sha256(img_path.read_bytes()).hexdigest(),
                         image_name=img_path.name, tip_id=tip.id if tip else None, kind=edition, notes=notes)
            log.info("Outbox ready: %s", outbox_path(today))
            return 0

        # 5) Email
        me = secrets.my_email or secrets.gmail_address
        if mode == "preview":
            to, cc, subject = [me], [], "[PREVIEW] " + subject
        else:
            to, cc = [secrets.dad_email], ([secrets.my_email] if secrets.my_email else [])
        msg = build_brief_email(sender=secrets.gmail_address, sender_name=cfg["email"]["sender_name"], to=to, cc=cc,
                                subject=subject, image_path=img_path, caption=caption,
                                firm_name=firm, notes=notes if mode == "preview" else [],
                                greeting=greeting, intro=intro)
        send(msg, secrets)

        if mode == "send":
            save_state(record_tip(state, tip, today, kind=edition))
            log.info("History updated.")
            if notes and secrets.my_email:
                send(build_alert_email(sender=secrets.gmail_address, to=secrets.my_email,
                                       subject=f"ℹ️ Market Brief sent – {len(notes)} housekeeping note(s)",
                                       body="Today's brief was sent successfully. A few things need your attention:\n\n"
                                            + "\n".join(f"• {n}" for n in notes)), secrets)
        log.info("=== Done ===")
        return 0

    except Exception as exc:  # noqa: BLE001 – any failure => alert you, never a broken image to Dad
        log.error("RUN FAILED: %s", exc)
        log.debug(traceback.format_exc())
        if mode == "build":
            write_outbox(today, status="error", reason=str(exc))
        if args.quiet_fail:
            log.warning("Not sent this time – a later scheduled slot will retry. (No alert email.)")
            return 0
        if mode in ("send", "preview"):
            me = secrets.my_email or secrets.gmail_address
            body = (
                f"The Daily Market Brief for {today.strftime('%A, %d %b %Y')} was NOT sent"
                f"{' to Dad' if mode == 'send' else ''}.\n\n"
                f"Reason: {exc}\n\n"
                "What to do: open GitHub > Actions > the failed run to see the full log. "
                "If it was a temporary data problem, click 'Run workflow' (mode: send) to retry.\n\n"
                f"Technical details:\n{traceback.format_exc()}\n"
                f"Time: {datetime.now().isoformat(timespec='seconds')}"
            )
            try:
                send(build_alert_email(sender=secrets.gmail_address, to=me,
                                       subject=f"⚠️ Market Brief NOT sent – {today.strftime('%a, %d %b %Y')}",
                                       body=body), secrets)
            except Exception as mail_exc:  # noqa: BLE001
                log.error("Could not send the alert email either: %s", mail_exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
