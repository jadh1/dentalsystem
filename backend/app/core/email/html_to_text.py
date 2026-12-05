"""Stdlib-only HTML → plain-text fallback for email (Phase 5 SUB-F).

Used by :meth:`EmailService.send_templated` when a template has no
hand-written ``.txt`` counterpart for the resolved locale — rather than
sending no plain-text part at all (the gap SUB-F named), or hand-writing
~120 locale/template combinations whose translation quality nobody here
can verify, every template gets a plain-text alternative derived from
the one HTML body that's already locale-correct.

No third-party dependency: these are small, structured transactional
emails (headings, paragraphs, one or two links), not arbitrary web
pages, so stdlib's ``html.parser`` is enough.
"""

from __future__ import annotations

from html.parser import HTMLParser

_BLOCK_TAGS = frozenset({"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "hr"})
_SKIP_TAGS = frozenset({"script", "style"})


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []
        self._skip_depth = 0
        self._current_href: str | None = None
        self._anchor_text_start = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")
        elif tag == "a":
            href = next((v for k, v in attrs if k == "href"), None)
            self._current_href = href
            self._anchor_text_start = len(self._parts)
        if tag == "br":
            self._parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")
        elif tag == "a" and self._current_href:
            anchor_text = "".join(self._parts[self._anchor_text_start :]).strip()
            # Only append the URL when it isn't already visible as text —
            # several templates already print the raw link as its own
            # anchor text, and doubling it reads as a copy-paste error.
            if anchor_text != self._current_href:
                self._parts.append(f" ({self._current_href})")
            self._current_href = None

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self._parts.append(data)

    def text(self) -> str:
        raw = "".join(self._parts)
        lines = [line.strip() for line in raw.splitlines()]
        out: list[str] = []
        last_blank = True  # collapse leading blank lines too
        for line in lines:
            if line:
                out.append(line)
                last_blank = False
            elif not last_blank:
                out.append("")
                last_blank = True
        while out and out[-1] == "":
            out.pop()
        return "\n".join(out)


def html_to_plain_text(html: str) -> str:
    """Derive a plain-text body from a rendered HTML email.

    Block-level tags (``p``, ``div``, ``li``, headings, ``br``, ...)
    become line breaks; consecutive blank lines collapse to one.
    ``<a href>`` text is followed by its URL in parentheses, unless the
    visible text already is that URL.
    """
    extractor = _TextExtractor()
    extractor.feed(html)
    extractor.close()
    return extractor.text()
