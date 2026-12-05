"""Phase 5 SUB-F — stdlib HTML -> plain-text email fallback."""

from app.core.email.html_to_text import html_to_plain_text


def test_strips_tags_and_keeps_block_breaks():
    html = "<html><body><p>Hola</p><p>Mundo</p></body></html>"
    text = html_to_plain_text(html)
    assert text == "Hola\n\nMundo"


def test_br_becomes_newline():
    html = "<p>Linea 1<br>Linea 2</p>"
    assert html_to_plain_text(html) == "Linea 1\nLinea 2"


def test_link_text_gets_url_appended():
    html = '<p>Ver presupuesto: <a href="https://app.example.com/b/123">Ver</a></p>'
    text = html_to_plain_text(html)
    assert "Ver (https://app.example.com/b/123)" in text


def test_link_whose_text_is_already_the_url_is_not_doubled():
    html = '<a href="https://app.example.com/b/123">https://app.example.com/b/123</a>'
    text = html_to_plain_text(html)
    assert text.count("https://app.example.com/b/123") == 1


def test_style_and_script_content_is_dropped():
    html = "<html><head><style>.x{color:red}</style></head><body><p>Hola</p></body></html>"
    text = html_to_plain_text(html)
    assert "color" not in text
    assert text == "Hola"


def test_collapses_multiple_blank_lines():
    html = "<p>A</p><div></div><div></div><p>B</p>"
    text = html_to_plain_text(html)
    assert "\n\n\n" not in text
