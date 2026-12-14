"""Patient-facing "Add to calendar" support for appointment emails.

Deliberately independent of `app.modules.calendar_sync` — that module is
the professional's own two-way Google/Outlook sync engine; this is a
one-way, read-only convenience for the *patient* receiving an email, with
no account, no OAuth, and no write-back to Dentisflow. Coupling the two
would make a patient-facing feature depend on a professional's own sync
state, which isn't the same feature and shouldn't share a failure domain.

Hand-rolls RFC 5545 (iCalendar) text rather than adding a dependency —
the subset needed here (one VEVENT, UTC times, a stable UID, SEQUENCE,
and METHOD:CANCEL for cancellations) is small and well-specified, and the
project's other working tree currently has an uncommitted dependency
migration in flight elsewhere (SA-2/PyJWT) — editing pyproject.toml/
uv.lock right now risks colliding with that unrelated, in-progress
change on the same files.
"""

from __future__ import annotations

import base64
import datetime as dt
from urllib.parse import quote, urlencode
from uuid import UUID

_CRLF = "\r\n"
_FOLD_LIMIT = 75


def _fold(line: str) -> str:
    """RFC 5545 §3.1: lines longer than 75 octets must be folded with a
    CRLF followed by a single leading space. Naive but correct for the
    ASCII-heavy, already-escaped content this module ever produces.

    Stage 1 acceptance review, 2026-12-14: confirmed live (reproduced
    directly, not assumed) that the previous version never terminated
    for any input needing more than one fold. Once the remaining tail
    was short enough to fit in one more line, it still unconditionally
    did ``line = " " + line[_FOLD_LIMIT:]`` *before* checking for more
    content -- with an empty tail, that produces the single string
    ``" "``, which is truthy, so ``while line:`` never saw an empty
    string and looped forever, appending ``" "`` forever. Any appointment
    summary long enough to need two folds (as little as ~150 characters
    -- a clinic name plus ordinary appointment text reaches this
    easily) would hang the sending worker indefinitely and exhaust its
    memory, every time. Fixed by checking for a non-empty tail *before*
    prepending the continuation space, so the loop can actually end on
    an empty string.
    """
    if len(line.encode("utf-8")) <= _FOLD_LIMIT:
        return line
    out = []
    while line:
        chunk, line = _take_up_to_fold_limit(line)
        out.append(chunk)
        if line:
            line = " " + line
    return _CRLF.join(out)


def _take_up_to_fold_limit(line: str) -> tuple[str, str]:
    """The longest prefix of ``line`` whose UTF-8 encoding is at most
    ``_FOLD_LIMIT`` octets, built one *character* at a time rather than
    sliced by character count.

    Stage 1 final evidence reconciliation, 2026-12-14: confirmed live
    that slicing by character count (the previous approach, kept
    deliberately to "avoid splitting a multi-byte sequence") produced
    continuation lines up to ~133 octets for an Arabic appointment
    summary -- nearly double the real RFC 5545 75-octet limit -- because
    avoiding a split mid-character is not the same guarantee as staying
    under the byte limit once each character can itself be 2-4 bytes.
    Accumulating real byte counts one whole character at a time gets
    both guarantees at once: the cut always falls on a character
    boundary (so no split sequence) *and* the resulting chunk is
    genuinely <= 75 octets.
    """
    size = 0
    for i, ch in enumerate(line):
        ch_size = len(ch.encode("utf-8"))
        if size + ch_size > _FOLD_LIMIT:
            return line[:i], line[i:]
        size += ch_size
    return line, ""


def _escape(value: str) -> str:
    """RFC 5545 §3.3.11 TEXT escaping — backslash, then the characters
    that are otherwise structural (semicolon, comma, newline)."""
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _utc_stamp(value: dt.datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.UTC)
    return value.astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")


def appointment_uid(appointment_id: UUID) -> str:
    """Stable across confirmation/reminder/reschedule emails for the SAME
    appointment, so a calendar app updates the one existing event instead
    of creating a duplicate each time a new email arrives — the exact
    "avoid duplicate calendar events" requirement."""
    return f"appointment-{appointment_id}@dentisflow.com"


def build_ics(
    *,
    appointment_id: UUID,
    start: dt.datetime,
    end: dt.datetime,
    summary: str,
    location: str = "",
    description: str = "",
    sequence: int = 0,
    cancelled: bool = False,
) -> bytes:
    """One VEVENT as a complete .ics file body.

    `sequence` must increment on every real change to a previously-sent
    event (reschedule) per RFC 5545 §3.8.7.4 — callers own tracking this
    (e.g. a reschedule count on the appointment), not guessed here.
    `cancelled=True` emits METHOD:CANCEL with STATUS:CANCELLED, the
    correct semantics for a calendar app to actually remove the event
    rather than leave a stale confirmed one behind.

    Deliberately carries no patient name, treatment detail, or any other
    sensitive clinical information — only what's needed to show a
    calendar entry (summary, time, clinic location).
    """
    method = "CANCEL" if cancelled else "REQUEST"
    status = "CANCELLED" if cancelled else "CONFIRMED"
    now = _utc_stamp(dt.datetime.now(dt.UTC))

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Dentisflow//Appointment Reminder//EN",
        "CALSCALE:GREGORIAN",
        f"METHOD:{method}",
        "BEGIN:VEVENT",
        f"UID:{appointment_uid(appointment_id)}",
        f"DTSTAMP:{now}",
        f"DTSTART:{_utc_stamp(start)}",
        f"DTEND:{_utc_stamp(end)}",
        f"SEQUENCE:{sequence}",
        f"STATUS:{status}",
        f"SUMMARY:{_escape(summary)}",
    ]
    if location:
        lines.append(f"LOCATION:{_escape(location)}")
    if description:
        lines.append(f"DESCRIPTION:{_escape(description)}")
    lines += ["END:VEVENT", "END:VCALENDAR"]

    return (_CRLF.join(_fold(line) for line in lines) + _CRLF).encode("utf-8")


def ics_attachment(ics_bytes: bytes, filename: str = "appointment.ics") -> dict:
    """``EmailMessage.attachments`` entry — ``ResendProvider`` forwards
    ``content`` to Resend's API verbatim, which expects base64 (per its
    own API contract), so the encoding happens here, once, rather than
    at every call site that wants to attach one of these."""
    return {"filename": filename, "content": base64.b64encode(ics_bytes).decode("ascii")}


def google_calendar_url(
    *, start: dt.datetime, end: dt.datetime, summary: str, location: str = "", description: str = ""
) -> str:
    """A plain web link — no OAuth, no account linkage. Works for
    anyone with a Google account, independent of whether Dentisflow's
    own professional-facing Google Calendar sync is configured at all."""
    params = {
        "action": "TEMPLATE",
        "text": summary,
        "dates": f"{_utc_stamp(start)}/{_utc_stamp(end)}",
    }
    if location:
        params["location"] = location
    if description:
        params["details"] = description
    return "https://calendar.google.com/calendar/render?" + urlencode(params, quote_via=quote)


def outlook_web_url(
    *, start: dt.datetime, end: dt.datetime, summary: str, location: str = "", description: str = ""
) -> str:
    params = {
        "path": "/calendar/action/compose",
        "rru": "addevent",
        "subject": summary,
        "startdt": start.astimezone(dt.UTC).isoformat(),
        "enddt": end.astimezone(dt.UTC).isoformat(),
    }
    if location:
        params["location"] = location
    if description:
        params["body"] = description
    return "https://outlook.live.com/calendar/0/deeplink/compose?" + urlencode(
        params, quote_via=quote
    )


def appointment_calendar_context(
    *,
    appointment_id: UUID,
    start: dt.datetime,
    end: dt.datetime,
    summary: str,
    location: str = "",
    sequence: int = 0,
    cancelled: bool = False,
) -> dict:
    """One call for every appointment-email context builder: the
    ``add_to_calendar`` dict the templates render (see
    ``templates/email/*/appointment_*.html``) plus the ``_ics_attachment``
    the email channel adapter reads (see ``channels/email_adapter.py``) —
    never built ad hoc at each of the four call sites in
    ``handlers.py``/``tasks.py``, which would drift the moment one of
    them changes and the others don't.

    No patient name, treatment detail, or other clinical information is
    included anywhere in this context — only what a calendar entry
    needs (summary, time, clinic location), matching the "no sensitive
    patient information in external calendar events" requirement.
    """
    ics_bytes = build_ics(
        appointment_id=appointment_id,
        start=start,
        end=end,
        summary=summary,
        location=location,
        sequence=sequence,
        cancelled=cancelled,
    )
    return {
        "add_to_calendar": {
            "google_url": google_calendar_url(
                start=start, end=end, summary=summary, location=location
            ),
            "outlook_url": outlook_web_url(
                start=start, end=end, summary=summary, location=location
            ),
        },
        "_ics_attachment": ics_attachment(ics_bytes),
    }
