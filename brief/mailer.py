"""Email via Gmail SMTP using an App Password (free).

The message is multipart so the image both SHOWS inline in the email body and
arrives as a normal PNG attachment Dad can download and forward on WhatsApp.
"""
from __future__ import annotations

import html
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

from brief.config import Secrets

log = logging.getLogger(__name__)


def brief_bodies(img_src: str, caption: str, firm_name: str, notes: list[str] | None = None,
                 greeting: str = "Good morning!",
                 intro: str = "Today's brief is attached and ready to forward.") -> tuple[str, str]:
    """Plain-text and HTML bodies of the brief email. img_src is the inline image reference (e.g. a cid: URL)."""
    notes = notes or []
    plain = (
        f"{greeting} {intro}\n\n"
        "WhatsApp caption (optional, copy & paste):\n"
        f"{caption}\n\n"
        "How to forward: open the attached PNG > Share > WhatsApp.\n"
        + "".join(f"\nNote: {n}" for n in notes)
        + f"\n\n— Automated Daily Market Brief for {firm_name}"
    )
    notes_html = "".join(
        f'<p style="margin:12px 0 0;padding:10px 12px;background:#FFF7E0;border-radius:8px;'
        f'font-size:13px;color:#7A5B00">⚠️ {html.escape(n)}</p>' for n in notes
    )
    body = f"""\
<!doctype html>
<html><body style="margin:0;padding:0;background:#EEF3F6;">
<div style="max-width:560px;margin:0 auto;padding:24px 16px;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#0B1F33;">
  <p style="font-size:17px;margin:0 0 6px;"><b>{html.escape(greeting)}</b></p>
  <p style="font-size:15px;margin:0 0 18px;color:#334155;">{html.escape(intro)}</p>
  <img src="{img_src}" alt="Daily Market Brief" width="528"
       style="width:100%;max-width:528px;height:auto;border-radius:12px;display:block;box-shadow:0 2px 12px rgba(0,0,0,.12);">
  <p style="font-size:13px;color:#64748B;margin:14px 0 4px;">WhatsApp caption (optional – press and hold to copy):</p>
  <div style="font-size:15px;line-height:1.45;background:#FFFFFF;border:1px solid #D7E2EA;border-radius:10px;padding:12px 14px;">{html.escape(caption)}</div>
  <p style="font-size:13px;color:#64748B;margin:16px 0 0;">To forward: open the attached <b>PNG</b> → Share → WhatsApp.</p>
  {notes_html}
  <p style="font-size:12px;color:#94A3B8;margin:22px 0 0;">Automated Daily Market Brief · {html.escape(firm_name)}</p>
</div>
</body></html>"""
    return plain, body


def build_brief_email(*, sender: str, sender_name: str, to: list[str], cc: list[str], subject: str,
                      image_path: Path, caption: str, firm_name: str, notes: list[str] | None = None,
                      greeting: str = "Good morning!",
                      intro: str = "Today's brief is attached and ready to forward.") -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((sender_name, sender))
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)

    cid = make_msgid(domain="genesys.brief")
    plain, body = brief_bodies(f"cid:{cid[1:-1]}", caption, firm_name, notes, greeting, intro)
    msg.set_content(plain)
    msg.add_alternative(body, subtype="html")

    png = Path(image_path).read_bytes()
    # Inline copy (shown in the body)…
    msg.get_payload()[1].add_related(png, maintype="image", subtype="png", cid=cid,
                                     filename=Path(image_path).name, disposition="inline")
    # …and a normal attachment (easy download / forward).
    msg.add_attachment(png, maintype="image", subtype="png", filename=Path(image_path).name)
    return msg


def build_alert_email(*, sender: str, to: str, subject: str, body: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Market Brief Alerts", sender))
    msg["To"] = to
    msg.set_content(body)
    return msg


def send(msg: EmailMessage, secrets: Secrets) -> None:
    """Send through Gmail (SSL, port 465).

    SMTP_HOST / SMTP_PORT / SMTP_SSL env vars exist only so the test suite can
    point this at a local fake mail server.
    """
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    use_ssl = os.environ.get("SMTP_SSL", "1") != "0"
    recipients = [a.strip() for f in ("To", "Cc") for a in (msg.get(f) or "").split(",") if a.strip()]
    log.info("Sending '%s' to %d recipient(s) via %s:%d", msg["Subject"], len(recipients), host, port)
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=60) as s:
            s.login(secrets.gmail_address, secrets.gmail_app_password)
            s.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=60) as s:
            s.send_message(msg)
    log.info("Email sent.")
