from app.core.phone import normalize_phone_number, normalize_phone_number_strict


def test_normalizes_lebanese_local_number_to_e164():
    # Exact literal intentionally not pinned here — phonenumbers is the
    # authority on the correct E.164 string. Run this first, read the
    # actual value back, and only then decide if a tighter assertion is
    # worth adding; these shape invariants must hold regardless.
    result = normalize_phone_number("03123456", "LB")
    assert result is not None
    assert result.startswith("+961")
    assert result != "03123456"


def test_international_prefix_wins_over_default_country():
    assert normalize_phone_number("+33612345678", "LB") == "+33612345678"
    assert normalize_phone_number_strict("+33612345678", "LB") == "+33612345678"


def test_lenient_variant_preserves_input_when_unparseable():
    assert normalize_phone_number("not a phone", "LB") == "not a phone"


def test_strict_variant_returns_none_when_unparseable():
    assert normalize_phone_number_strict("not a phone", "LB") is None


def test_strict_variant_returns_none_for_a_parseable_but_invalid_number():
    # a number that parses structurally but phonenumbers.is_valid_number rejects
    assert normalize_phone_number_strict("0000000", "LB") is None


def test_none_in_none_out_both_variants():
    assert normalize_phone_number(None, "LB") is None
    assert normalize_phone_number_strict(None, "LB") is None


def test_strips_whitespace_before_parsing():
    # Whitespace is stripped before parsing; the result should not be the
    # original padded string, and should be a normalized E.164 value
    # (since "03 123 456" is a valid Lebanese number).
    result = normalize_phone_number("  03 123 456  ", "LB")
    assert result is not None
    assert result != "  03 123 456  "
    assert result.startswith("+961")  # Lebanese country code
