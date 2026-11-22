import email
import socket
import sys
from email import policy
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from brief.config import load_config  # noqa: E402
from brief.trading_calendar import TradingCalendar  # noqa: E402


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def cal():
    return TradingCalendar()


@pytest.fixture
def smtp_server(monkeypatch):
    """A local fake SMTP server. Captures messages instead of sending them anywhere."""
    from aiosmtpd.controller import Controller

    class Handler:
        def __init__(self):
            self.messages = []

        async def handle_DATA(self, server, session, envelope):
            msg = email.message_from_bytes(envelope.content, policy=policy.default)
            self.messages.append({"rcpt": list(envelope.rcpt_tos), "msg": msg})
            return "250 OK"

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    handler = Handler()
    ctrl = Controller(handler, hostname="127.0.0.1", port=port)
    ctrl.start()
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("SMTP_PORT", str(port))
    monkeypatch.setenv("SMTP_SSL", "0")
    monkeypatch.setenv("GMAIL_ADDRESS", "sender@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    monkeypatch.setenv("DAD_EMAIL", "dad@example.com")
    monkeypatch.setenv("MY_EMAIL", "me@example.com")
    yield handler
    ctrl.stop()
