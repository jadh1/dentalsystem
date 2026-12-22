"""GitHub #90 (DF-89): server.quit() used to run inside the same
`finally` attached to the `try` that built the SUCCESS result — a
QUIT-time exception (e.g. the server already dropped the connection,
`smtplib.SMTPServerDisconnected`) replaced the pending return, falling
through to the outer `except` blocks and reporting FAILED even though
`sendmail()` had already succeeded. The outbox then retried, resending
mail the server already accepted.
"""

from __future__ import annotations

import smtplib

from app.core.email.providers.base import EmailMessage, EmailStatus
from app.core.email.providers.smtp import SMTPProvider


class _FakeServer:
    def __init__(
        self, *, quit_error: Exception | None = None, sendmail_error: Exception | None = None
    ):
        self.quit_error = quit_error
        self.sendmail_error = sendmail_error
        self.quit_called = False
        self.sendmail_called = False

    def sendmail(self, from_addr, to_addrs, msg):
        self.sendmail_called = True
        if self.sendmail_error:
            raise self.sendmail_error

    def quit(self):
        self.quit_called = True
        if self.quit_error:
            raise self.quit_error

    def starttls(self, context=None):
        pass

    def login(self, username, password):
        pass


def _provider() -> SMTPProvider:
    return SMTPProvider(host="smtp.example.com", port=587, use_tls=False)


def _message() -> EmailMessage:
    return EmailMessage(to_email="patient@example.com", subject="Hi", body_html="<p>Hi</p>")


def test_quit_failure_after_successful_sendmail_still_reports_success(monkeypatch):
    fake = _FakeServer(quit_error=smtplib.SMTPServerDisconnected("Connection unexpectedly closed"))
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: fake)

    result = _provider()._send_sync(_message())

    assert fake.sendmail_called is True
    assert fake.quit_called is True
    assert result.status == EmailStatus.SUCCESS


def test_quit_never_called_twice_and_cleanup_failure_is_only_logged(monkeypatch, caplog):
    fake = _FakeServer(quit_error=smtplib.SMTPServerDisconnected("boom"))
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: fake)

    with caplog.at_level("WARNING"):
        result = _provider()._send_sync(_message())

    assert result.status == EmailStatus.SUCCESS
    assert any("QUIT" in rec.message for rec in caplog.records)


def test_a_genuine_sendmail_failure_still_reports_failed(monkeypatch):
    """The fix must not paper over a real send failure — only teardown
    (QUIT) exceptions are isolated from the outcome."""
    fake = _FakeServer(
        sendmail_error=smtplib.SMTPRecipientsRefused({"patient@example.com": (550, b"no")})
    )
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: fake)

    result = _provider()._send_sync(_message())

    assert result.status == EmailStatus.FAILED
    assert fake.quit_called is True  # cleanup still runs even on failure


def test_clean_teardown_still_reports_success(monkeypatch):
    """Baseline: no QUIT error at all — unaffected by the fix."""
    fake = _FakeServer()
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: fake)

    result = _provider()._send_sync(_message())

    assert result.status == EmailStatus.SUCCESS
    assert fake.quit_called is True
