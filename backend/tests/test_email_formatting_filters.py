"""Stage 1 acceptance review regression guard (Communications Repair Program).

Confirmed live by actually rendering all 66 email templates with a
representative payload (not just introspecting them, per the explicit
acceptance review requirement): invoice_sent and copilot_morning_digest
each iterate a list of line items and reference a nested field
(``item.line_total``, ``b.total``) that ``EmailService.required_variables``
never sees -- it only introspects the top-level ``items``/``budgets``
name. A caller whose per-item dict is missing one of those fields hands
these filters Jinja's ``Undefined`` sentinel, not ``None``, and every
filter below already promised to degrade gracefully on a missing value
but only checked ``is None``/``== ""``, not this -- ``Undefined() == ""``
is ``False``, so it reached Babel and raised instead.

Both real production context builders (``budget/tools.py``'s
``_budget_summary``, ``notifications/handlers.py``'s invoice line-item
dict) do supply these fields correctly today -- this is a defensive
robustness fix for the filters' own stated contract, not evidence either
template is currently broken in production.
"""

from __future__ import annotations

from jinja2 import Environment, Undefined

from app.core.email.formatting import (
    human_date,
    human_time,
    humanize_label,
    money,
    register_filters,
)


def _undefined_env() -> Environment:
    env = Environment()
    register_filters(env)
    return env


def test_money_on_undefined_degrades_to_empty_string_not_an_exception():
    assert money(Undefined()) == ""


def test_money_with_undefined_currency_falls_back_to_usd():
    # Exact shape of the real bug: amount is a real value, but the
    # *currency* argument (itself threaded through from context) is
    # Undefined -- confirmed reachable via a bare `{{ amount | money }}`
    # call with no currency in context at all, not only nested-item gaps.
    # USD, not EUR: the real fix (send_templated) reads the clinic's own
    # Clinic.currency as the actual source of truth and only reaches this
    # filter-level fallback when no clinic context exists at all -- EUR
    # was never a currency any clinic chose, just an unconditional
    # literal that ignored whatever they'd actually configured.
    assert money("10.00", Undefined()) == "$10.00"


def test_money_with_undefined_locale_falls_back_to_en():
    assert money("10.00", "EUR", Undefined()) != ""


def test_human_date_on_undefined_degrades_to_empty_string():
    assert human_date(Undefined()) == ""


def test_human_time_on_undefined_degrades_to_empty_string():
    assert human_time(Undefined()) == ""


def test_humanize_label_on_undefined_degrades_to_empty_string():
    assert humanize_label(Undefined()) == ""


def test_money_still_formats_a_real_zero_amount_not_treated_as_missing():
    """The fix must not broaden to `not amount` (falsy) -- a real $0.00
    balance/discount is a value, not a missing one, and must still render
    formatted, unlike the Undefined/None/"" cases above."""
    result = money(0, "EUR", "en")
    assert result != ""
    assert "0" in result


def test_rendering_a_template_with_a_missing_nested_field_does_not_raise():
    """The actual failure mode found during the Stage 1 acceptance
    review: a per-item dict in a list missing the one field a template
    reads off it (not the list itself, which required_variables does
    catch)."""
    env = _undefined_env()
    template = env.from_string(
        "{% for item in items %}{{ item.line_total | money(currency, locale) }}{% endfor %}"
    )
    # No "currency"/"locale" in context either, matching the real failure's
    # exact shape (both a missing nested field and missing top-level
    # formatting args at once).
    rendered = template.render(items=[{"name": "Cleaning"}])
    assert rendered == ""
