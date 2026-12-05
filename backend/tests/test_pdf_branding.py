"""Shared clinic-logo rendering helper (Phase 7 "Logo-in-PDF")."""

from app.core.pdf_branding import logo_html


def test_logo_html_renders_an_img_with_the_escaped_src():
    html = logo_html("https://cdn.example.com/logo.png")
    assert "<img" in html
    assert 'src="https://cdn.example.com/logo.png"' in html
    assert 'class="clinic-logo"' in html


def test_logo_html_escapes_the_src_value():
    html = logo_html('x" onerror="alert(1)')
    # The quote that would break out of the src="" attribute is escaped —
    # the raw breakout pattern never appears, even though the (now inert)
    # word "onerror=" does, quoted, inside the single src value.
    assert 'src="x" onerror="alert(1)"' not in html
    assert "&quot;" in html


def test_logo_html_empty_when_unset():
    assert logo_html(None) == ""
    assert logo_html("") == ""


def test_logo_html_accepts_custom_class_and_height():
    html = logo_html("data:image/png;base64,abc", css_class="my-logo", max_height="40mm")
    assert 'class="my-logo"' in html
    assert "max-height:40mm" in html
