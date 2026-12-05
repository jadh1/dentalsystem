"""Shared clinic-logo rendering for every module's WeasyPrint PDF generator.

Each module keeps its own HTML template and escaping convention — this
only centralizes the one piece that was duplicated by omission (Phase 7
"Logo-in-PDF"): turning a clinic's stored logo value into a safe `<img>`
tag, so a future format change is one edit, not five.
"""

from __future__ import annotations

from html import escape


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
