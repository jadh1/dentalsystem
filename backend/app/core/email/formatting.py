"""Centralized, locale-aware formatting for email templates.

Found live, 2026-12-13: real delivered emails showed raw internal values
— ISO date strings ("2026-12-18"), 24h time strings ("10:30"), snake_case
enum values ("credit_card") — passed straight through to the template
with no formatting at all. `handlers.py`'s context-building code builds
dozens of these dicts across the notification pathways; rather than
auditing and retrofitting every call site to pre-format (a much larger,
more error-prone change spread across unrelated business logic), these
filters are registered on the shared Jinja environment (`service.py`) so
every template applies them at the one point that actually needs to
know about presentation: the render step itself. A context builder can
keep passing a raw ISO date or a bare enum string; the template decides
how to show it.

Uses Babel (already a dependency — see `app/core/utils/currency.py`) for
real locale data: weekday/month names, and which day-period marker a
locale actually uses (Arabic's ar locale renders "ص"/"م", not a forced
English "AM"/"PM").
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from babel.dates import format_date as _babel_format_date
from babel.dates import format_time as _babel_format_time
from jinja2 import Undefined

from app.core.utils.currency import format_currency


#: Stage 1 acceptance review, 2026-12-14: confirmed live by actually
#: rendering all 66 templates with representative payloads (not just
#: introspecting them) -- invoice_sent/copilot_morning_digest iterate a
#: list of line items and only ``required_variables()`` (which only sees
#: the top-level ``items``/``budgets`` name, never the per-item fields
#: each template reads off it, like ``item.line_total``) is ever checked.
#: A caller whose per-item dict is missing one of those nested fields
#: hands this module Jinja's ``Undefined`` sentinel, not ``None`` -- and
#: every filter below already promised "never raise, degrade to showing
#: nothing/unformatted" for a missing value, but only checked `is None`/
#: `== ""`, not this. ``Undefined() == ""`` is `False` (confirmed), so
#: the existing guards silently let it through to Babel, which raised
#: (`TypeError`/`decimal.InvalidOperation`) instead of degrading. Fixed
#: once here, not per-filter ad hoc, since every filter takes the exact
#: same "missing value" argument shape.
def _is_missing(value: object) -> bool:
    return value is None or value == "" or isinstance(value, Undefined)


#: Explicit day-before-month, full-weekday pattern — the literal format
#: requested ("Friday, 18 December 2026"), applied consistently across
#: locales rather than each locale's own idiosyncratic convention, which
#: would otherwise need a review of punctuation/ordering per language.
_DATE_PATTERN = "EEEE, d MMMM y"
#: 12-hour clock with a locale-appropriate day-period marker (babel
#: renders the real marker for the locale, e.g. Arabic ص/م, not a forced
#: English AM/PM).
_TIME_PATTERN = "h:mm a"


#: Generic fallback for any snake_case/enum value with no explicit
#: translation below: "credit_card" -> "Credit card". Real per-locale
#: translations belong in i18n, not here — this only guarantees emails
#: never show a raw identifier, not that every label is perfectly
#: worded in every language.
def _title_from_identifier(value: str) -> str:
    words = value.replace("-", "_").split("_")
    if not words:
        return value
    first, *rest = words
    return " ".join([first.capitalize(), *rest])


#: Known enum values with an explicit, reviewed label per locale — add
#: an entry here (not a one-off template patch) when a specific value
#: needs a better label than the generic title-case fallback produces.
_KNOWN_LABELS: dict[str, dict[str, str]] = {
    "en": {
        "credit_card": "Credit card",
        "debit_card": "Debit card",
        "cash": "Cash",
        "bank_transfer": "Bank transfer",
        "check": "Check",
        "confirmed": "Confirmed",
        "cancelled": "Cancelled",
        "pending": "Pending",
        "completed": "Completed",
        "ready": "Ready",
    },
    "fr": {
        "credit_card": "Carte de crédit",
        "debit_card": "Carte de débit",
        "cash": "Espèces",
        "bank_transfer": "Virement bancaire",
        "check": "Chèque",
        "confirmed": "Confirmé",
        "cancelled": "Annulé",
        "pending": "En attente",
        "completed": "Terminé",
        "ready": "Prêt",
    },
    "ar": {
        "credit_card": "بطاقة ائتمان",
        "debit_card": "بطاقة خصم",
        "cash": "نقدًا",
        "bank_transfer": "تحويل بنكي",
        "check": "شيك",
        "confirmed": "مؤكد",
        "cancelled": "ملغى",
        "pending": "قيد الانتظار",
        "completed": "مكتمل",
        "ready": "جاهز",
    },
}


def _coerce_date(value: dt.date | dt.datetime | str) -> dt.date | None:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    if isinstance(value, str):
        try:
            return dt.date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _coerce_time(value: dt.time | dt.datetime | str) -> dt.time | None:
    if isinstance(value, dt.datetime):
        return value.time()
    if isinstance(value, dt.time):
        return value
    if isinstance(value, str):
        value = value.strip()
        # A full ISO datetime ("2026-12-18T10:30:00+00:00") — the shape
        # context builders get from ``some_datetime.isoformat()`` — not
        # just a bare "HH:MM". Try this first; a bare "HH:MM" also
        # satisfies the "T" check being absent, falling through below.
        if "T" in value:
            try:
                return dt.datetime.fromisoformat(value).time()
            except ValueError:
                return None
        try:
            hour, minute = value[:5].split(":")
            return dt.time(int(hour), int(minute))
        except (ValueError, IndexError):
            return None
    return None


def human_date(value: dt.date | dt.datetime | str | None, locale: str = "en") -> str:
    """ "2026-12-18" (or a date/datetime) -> "Friday, 18 December 2026".

    Returns the original value unchanged (stringified) if it isn't a
    recognizable date — never raises on unexpected input, since a
    formatting filter failing must never be the reason an email doesn't
    send.
    """
    if _is_missing(value):
        return ""
    parsed = _coerce_date(value)
    if parsed is None:
        return str(value)
    return _babel_format_date(parsed, format=_DATE_PATTERN, locale=_babel_locale(locale))


def human_time(value: dt.time | dt.datetime | str | None, locale: str = "en") -> str:
    """ "10:30" (or a time/datetime) -> "10:30 AM" (locale-appropriate marker)."""
    if _is_missing(value):
        return ""
    parsed = _coerce_time(value)
    if parsed is None:
        return str(value)
    return _babel_format_time(parsed, format=_TIME_PATTERN, locale=_babel_locale(locale))


def humanize_label(value: str | None, locale: str = "en") -> str:
    """ "credit_card" -> "Credit card" (or a reviewed per-locale label)."""
    if _is_missing(value):
        return ""
    known = _KNOWN_LABELS.get(locale, _KNOWN_LABELS["en"])
    if value in known:
        return known[value]
    return _title_from_identifier(value)


def money(
    amount: Decimal | float | int | str | None,
    currency: str = "USD",
    locale: str = "en",
) -> str:
    """Route every email amount through the same formatter PDFs/reports
    already use (``app/core/utils/currency.format_currency``) — never a
    bare ``{{ total }}`` float with no symbol or decimal precision.

    A string that isn't a plain number (e.g. a caller that pre-formatted
    it already, "$220.00") is returned unchanged rather than raising —
    not every context-building call site has been migrated to pass a
    raw numeric amount yet; this filter degrades to "don't reformat"
    rather than breaking the send over a call site it doesn't recognize.
    ``currency``/``locale`` themselves fall back to this filter's own
    defaults when missing (e.g. a per-item dict in a list that doesn't
    carry its own currency override) rather than being forwarded to
    Babel as Undefined.
    """
    if _is_missing(amount):
        return ""
    if _is_missing(currency):
        currency = "USD"
    if _is_missing(locale):
        locale = "en"
    if isinstance(amount, str):
        try:
            amount = Decimal(amount)
        except Exception:
            return amount
    return format_currency(amount, currency, locale=_babel_locale(locale))


#: Found live, 2026-12-13: base.html's footer defaulted to hardcoded
#: Spanish ("Este email fue enviado por ...") whenever a caller didn't
#: pass its own `footer_sent_by` — confirmed in real delivered English
#: test mail. One sentence, so a small explicit table beats routing it
#: through the full i18n catalog for this single string.
_FOOTER_SENT_BY: dict[str, str] = {
    "en": "This email was sent by {name}",
    "fr": "Cet e-mail a été envoyé par {name}",
    "ar": "تم إرسال هذا البريد الإلكتروني بواسطة {name}",
    "es": "Este email fue enviado por {name}",
}


def footer_sent_by(name: str, locale: str = "en") -> str:
    template = _FOOTER_SENT_BY.get(locale, _FOOTER_SENT_BY["en"])
    return template.format(name=name)


def _babel_locale(locale: str) -> str:
    """BCP 47 ("en", "pt-BR") -> POSIX ("en", "pt_BR"); babel only
    accepts the latter. Unknown locales fall through to Babel's own
    default rather than being special-cased here."""
    return locale.replace("-", "_")


def register_filters(env) -> None:
    """Register every formatting filter on the shared Jinja environment
    (called once from ``EmailService._initialize()``) — the templates
    call ``{{ value | human_date(locale) }}`` etc. themselves."""
    env.filters["human_date"] = human_date
    env.filters["human_time"] = human_time
    env.filters["humanize_label"] = humanize_label
    env.filters["money"] = money
    env.filters["footer_sent_by"] = footer_sent_by
