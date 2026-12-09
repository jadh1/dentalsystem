"""Shared clinic-logo rendering for every module's WeasyPrint PDF generator.

Each module keeps its own HTML template and escaping convention — this
only centralizes the one piece that was duplicated by omission (Phase 7
"Logo-in-PDF"): turning a clinic's stored logo value into a safe `<img>`
tag, so a future format change is one edit, not five.
"""

from __future__ import annotations

from html import escape
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.auth.models import Clinic


def logo_html(
    logo: str | None,
    *,
    css_class: str = "clinic-logo",
    max_height: str = "20mm",
) -> str:
    """Return a logo `<div>` for ``logo``, or ``""`` if unset.

    ``logo`` is expected to already be a safe ``src`` value (a data: URL
    or an http(s) URL), never raw HTML — this still escapes it as a plain
    attribute value, the same defensive posture every other field in
    these renderers already uses.
    """
    if not logo:
        return ""
    return (
        f'<div class="{css_class}">'
        f'<img src="{escape(str(logo))}" alt="logo" style="max-height:{max_height}" />'
        "</div>"
    )


def assert_real_clinic_or_none(clinic: Clinic | None) -> None:
    """The one explicit PDF-generation input contract: every renderer's
    ``clinic`` argument is either ``None`` or a real ``Clinic`` ORM
    instance (with ``.organization`` eager-loaded, for
    ``effective_timezone()``) — never a raw SQL row.

    A raw ``Row`` from a hand-written ``SELECT`` duck-types just enough
    (``.name``, ``.address``, ``.settings``, ...) to pass silently into
    a renderer and then crash — or, inside a broad ``try/except``, fail
    *silently* — deep inside on the first attribute a plain column list
    didn't happen to include (``.timezone``, ``.organization``). That
    exact defect shipped twice in ``budget``'s public-PDF paths
    (``public_router.py``, ``workflow.py``) before being found and
    fixed (2026-12-09) — this call is what stops a third one, in any
    module, from reaching the same failure mode.

    Call this as the first line of every PDF service's public
    ``generate_pdf`` entry point.
    """
    if clinic is None:
        return
    from app.core.auth.models import Clinic as _Clinic

    if not isinstance(clinic, _Clinic):
        raise TypeError(
            "PDF generation requires a real Clinic ORM instance (fetched via "
            "db.get(Clinic, clinic_id, options=[selectinload(Clinic.organization)]) "
            "or an equivalent ORM query) or None — got "
            f"{type(clinic).__name__}. A raw SQL row is not an acceptable "
            "substitute: it duck-types enough to pass here but lacks "
            ".organization, so anything calling effective_timezone(clinic) "
            "fails later."
        )
