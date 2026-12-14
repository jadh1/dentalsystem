"""Patient-facing calendar invite generation (email design-system rebuild,
2026-12-13). Hand-rolled RFC 5545 text — see ics.py's module docstring for
why no external dependency was added.
"""

from __future__ import annotations

import base64
import datetime as dt
from uuid import uuid4

import pytest

from app.core.email.ics import (
    _escape,
    appointment_calendar_context,
    appointment_uid,
    build_ics,
    google_calendar_url,
    ics_attachment,
    outlook_web_url,
)

START = dt.datetime(2026, 12, 18, 10, 30, tzinfo=dt.UTC)
END = dt.datetime(2026, 12, 18, 11, 0, tzinfo=dt.UTC)


def _parse(ics_bytes: bytes) -> dict[str, str]:
    """Minimal line parser for assertions — not a full RFC 5545 reader,
    just enough to check the specific fields this module writes."""
    text = ics_bytes.decode("utf-8")
    assert text.endswith("\r\n")
    fields: dict[str, str] = {}
    for line in text.split("\r\n"):
        if ":" in line and line.split(":", 1)[0].isupper():
            key, _, value = line.partition(":")
            fields[key] = value
    return fields


def test_build_ics_has_required_vevent_fields():
    aid = uuid4()
    fields = _parse(
        build_ics(appointment_id=aid, start=START, end=END, summary="Dental appointment")
    )
    assert fields["DTSTART"] == "20261218T103000Z"
    assert fields["DTEND"] == "20261218T110000Z"
    assert fields["UID"] == appointment_uid(aid)
    assert fields["SEQUENCE"] == "0"
    assert fields["STATUS"] == "CONFIRMED"
    assert fields["METHOD"] == "REQUEST"
    assert fields["SUMMARY"] == "Dental appointment"


def test_uid_is_stable_for_the_same_appointment():
    """Confirmation, reminder, and reschedule emails for one appointment
    must carry the identical UID so a calendar app updates one event
    instead of creating duplicates."""
    aid = uuid4()
    first = _parse(build_ics(appointment_id=aid, start=START, end=END, summary="x"))
    second = _parse(build_ics(appointment_id=aid, start=END, end=END, summary="y", sequence=1))
    assert first["UID"] == second["UID"]


def test_different_appointments_get_different_uids():
    a = _parse(build_ics(appointment_id=uuid4(), start=START, end=END, summary="x"))
    b = _parse(build_ics(appointment_id=uuid4(), start=START, end=END, summary="x"))
    assert a["UID"] != b["UID"]


def test_cancelled_emits_cancel_method_and_status():
    fields = _parse(
        build_ics(
            appointment_id=uuid4(),
            start=START,
            end=END,
            summary="x",
            sequence=2,
            cancelled=True,
        )
    )
    assert fields["METHOD"] == "CANCEL"
    assert fields["STATUS"] == "CANCELLED"
    assert fields["SEQUENCE"] == "2"


def test_sequence_increments_for_reschedule():
    fields = _parse(
        build_ics(appointment_id=uuid4(), start=START, end=END, summary="x", sequence=1)
    )
    assert fields["SEQUENCE"] == "1"


def test_text_fields_are_escaped():
    """A comma or semicolon in a summary/location must not corrupt the
    VEVENT structure (RFC 5545 §3.3.11)."""
    fields = _parse(
        build_ics(
            appointment_id=uuid4(),
            start=START,
            end=END,
            summary="Clinic A; Room 2, North Wing",
        )
    )
    assert fields["SUMMARY"] == "Clinic A\\; Room 2\\, North Wing"


def test_naive_datetime_is_treated_as_utc():
    naive_start = dt.datetime(2026, 12, 18, 10, 30)
    naive_end = dt.datetime(2026, 12, 18, 11, 0)
    fields = _parse(
        build_ics(appointment_id=uuid4(), start=naive_start, end=naive_end, summary="x")
    )
    assert fields["DTSTART"] == "20261218T103000Z"


def test_no_patient_name_or_treatment_detail_can_leak_into_the_event():
    """The function signature itself has no parameter for patient name or
    treatment detail — this test pins that contract so a future edit
    can't quietly add one."""
    import inspect

    params = set(inspect.signature(build_ics).parameters)
    assert "patient_name" not in params
    assert "treatment" not in params
    assert "patient" not in params


def test_ics_attachment_is_valid_base64_of_the_same_bytes():
    raw = build_ics(appointment_id=uuid4(), start=START, end=END, summary="x")
    attachment = ics_attachment(raw, filename="invite.ics")
    assert attachment["filename"] == "invite.ics"
    assert base64.b64decode(attachment["content"]) == raw


def test_google_calendar_url_encodes_the_correct_date_range():
    url = google_calendar_url(start=START, end=END, summary="Dental appointment")
    assert "calendar.google.com" in url
    assert "20261218T103000Z%2F20261218T110000Z" in url


def test_outlook_web_url_uses_iso_timestamps():
    url = outlook_web_url(start=START, end=END, summary="Dental appointment")
    assert "outlook.live.com" in url
    assert "2026-12-18" in url


def test_appointment_calendar_context_shape():
    ctx = appointment_calendar_context(
        appointment_id=uuid4(),
        start=START,
        end=END,
        summary="Dental appointment",
        location="Dentisflow Demo Clinic",
    )
    assert set(ctx.keys()) == {"add_to_calendar", "_ics_attachment"}
    assert "google_url" in ctx["add_to_calendar"]
    assert "outlook_url" in ctx["add_to_calendar"]
    assert ctx["_ics_attachment"]["filename"] == "appointment.ics"
    decoded = base64.b64decode(ctx["_ics_attachment"]["content"])
    assert b"BEGIN:VCALENDAR" in decoded
    assert b"Dental appointment" in decoded


def test_long_summary_is_folded_at_75_octets():
    """RFC 5545 requires folding lines over 75 octets — a long clinic
    name in SUMMARY must not produce an invalid (unfolded) line."""
    long_summary = "A" * 200
    raw = build_ics(appointment_id=uuid4(), start=START, end=END, summary=long_summary)
    for line in raw.decode("utf-8").split("\r\n"):
        if line.startswith(" "):
            continue  # a folded continuation line
        assert len(line.encode("utf-8")) <= 75, f"unfolded line too long: {line!r}"


@pytest.mark.parametrize(
    "summary",
    [
        pytest.param(
            "موعد أسنان في عيادة الابتسامة الجميلة لصيانة الأسنان الدورية "
            "والعناية الوقائية الشاملة لكل المرضى" * 2,
            id="arabic",
        ),
        pytest.param(
            "Rendez-vous dentaire à la clinique pour un détartrage complet "
            "et une évaluation générale" * 2,
            id="french_accented",
        ),
    ],
)
def test_multibyte_summary_folds_within_the_real_byte_limit(summary):
    """Stage 1 final evidence reconciliation, 2026-12-14: confirmed live
    that folding by character count (not byte count) produced SUMMARY
    lines up to ~133 octets for Arabic content -- nearly double the real
    RFC 5545 75-octet limit, because a 75-*character* slice of
    multi-byte text is not a 75-*octet* slice. Every non-continuation
    line must stay within the real byte limit for any locale, not just
    ASCII-heavy English."""
    raw = build_ics(appointment_id=uuid4(), start=START, end=END, summary=summary)
    text = raw.decode("utf-8")
    for line in text.split("\r\n"):
        if line.startswith(" "):
            continue
        assert len(line.encode("utf-8")) <= 75, f"unfolded line too long: {line!r}"

    # The fold must also be reversible: unfolding (dropping each CRLF +
    # its one leading space) must reproduce exactly the escaped summary
    # that went in -- folding correctly is worthless if it silently
    # drops or duplicates a character at the seam.
    unfolded = text.replace("\r\n ", "")
    summary_line = next(line for line in unfolded.split("\r\n") if line.startswith("SUMMARY:"))
    assert summary_line[len("SUMMARY:") :] == _escape(summary)
