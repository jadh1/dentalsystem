"""Signed OAuth `state` token: sign/verify round trip + tamper/mismatch
rejection. No HTTP, no DB — pure unit tests."""

from uuid import uuid4

import pytest

from app.modules.calendar_sync.state import InvalidOAuthStateError, sign_state, verify_state


def test_round_trip_succeeds():
    clinic_id, user_id = uuid4(), uuid4()
    token = sign_state(clinic_id=clinic_id, user_id=user_id, provider="google")
    # Does not raise.
    verify_state(token, clinic_id=clinic_id, user_id=user_id, provider="google")


def test_wrong_clinic_rejected():
    clinic_id, user_id = uuid4(), uuid4()
    token = sign_state(clinic_id=clinic_id, user_id=user_id, provider="google")
    with pytest.raises(InvalidOAuthStateError):
        verify_state(token, clinic_id=uuid4(), user_id=user_id, provider="google")


def test_wrong_user_rejected():
    clinic_id, user_id = uuid4(), uuid4()
    token = sign_state(clinic_id=clinic_id, user_id=user_id, provider="google")
    with pytest.raises(InvalidOAuthStateError):
        verify_state(token, clinic_id=clinic_id, user_id=uuid4(), provider="google")


def test_wrong_provider_rejected():
    clinic_id, user_id = uuid4(), uuid4()
    token = sign_state(clinic_id=clinic_id, user_id=user_id, provider="google")
    with pytest.raises(InvalidOAuthStateError):
        verify_state(token, clinic_id=clinic_id, user_id=user_id, provider="microsoft")


def test_tampered_token_rejected():
    clinic_id, user_id = uuid4(), uuid4()
    token = sign_state(clinic_id=clinic_id, user_id=user_id, provider="google")
    tampered = token[:-4] + ("A" * 4 if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(InvalidOAuthStateError):
        verify_state(tampered, clinic_id=clinic_id, user_id=user_id, provider="google")


def test_garbage_token_rejected():
    with pytest.raises(InvalidOAuthStateError):
        verify_state("not-a-jwt", clinic_id=uuid4(), user_id=uuid4(), provider="google")
