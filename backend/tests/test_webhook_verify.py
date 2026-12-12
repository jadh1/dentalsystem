"""Direct unit tests for verify_resend_signature (SUB-A task 3) — kept
separate from the route so the Svix signature/timestamp logic is
testable without FastAPI's TestClient."""

import base64
import hashlib
import hmac
import time

from app.core.email.webhook_verify import verify_resend_signature

_SECRET = "whsec_" + base64.b64encode(b"test-signing-key-bytes!").decode()


def _sign(secret: str, svix_id: str, svix_timestamp: str, raw_body: bytes) -> str:
    decoded_key = base64.b64decode(secret.removeprefix("whsec_"))
    signed_content = f"{svix_id}.{svix_timestamp}.{raw_body.decode()}".encode()
    digest = hmac.new(decoded_key, signed_content, hashlib.sha256).digest()
    return f"v1,{base64.b64encode(digest).decode()}"


def test_valid_signature_is_accepted():
    svix_id = "msg_123"
    svix_timestamp = str(int(time.time()))
    raw_body = b'{"type": "email.sent"}'
    signature = _sign(_SECRET, svix_id, svix_timestamp, raw_body)

    assert verify_resend_signature(_SECRET, svix_id, svix_timestamp, raw_body, signature) is True


def test_tampered_body_is_rejected():
    svix_id = "msg_123"
    svix_timestamp = str(int(time.time()))
    signature = _sign(_SECRET, svix_id, svix_timestamp, b'{"type": "email.sent"}')

    assert (
        verify_resend_signature(
            _SECRET, svix_id, svix_timestamp, b'{"type": "email.bounced"}', signature
        )
        is False
    )


def test_wrong_secret_is_rejected():
    svix_id = "msg_123"
    svix_timestamp = str(int(time.time()))
    raw_body = b'{"type": "email.sent"}'
    signature = _sign(_SECRET, svix_id, svix_timestamp, raw_body)
    other_secret = "whsec_" + base64.b64encode(b"a-completely-different-key!!").decode()

    assert (
        verify_resend_signature(other_secret, svix_id, svix_timestamp, raw_body, signature) is False
    )


def test_malformed_signature_header_is_rejected_not_raised():
    svix_id = "msg_123"
    svix_timestamp = str(int(time.time()))
    raw_body = b'{"type": "email.sent"}'

    assert (
        verify_resend_signature(_SECRET, svix_id, svix_timestamp, raw_body, "not-a-valid-sig")
        is False
    )


def test_one_of_multiple_space_separated_signatures_matching_is_accepted():
    svix_id = "msg_123"
    svix_timestamp = str(int(time.time()))
    raw_body = b'{"type": "email.sent"}'
    real_signature = _sign(_SECRET, svix_id, svix_timestamp, raw_body)
    header = f"v1,bm9ub25zZW5zZQ== {real_signature}"

    assert verify_resend_signature(_SECRET, svix_id, svix_timestamp, raw_body, header) is True


def test_stale_timestamp_is_rejected_even_with_valid_signature():
    svix_id = "msg_123"
    stale_timestamp = str(int(time.time()) - 600)  # 10 minutes ago
    raw_body = b'{"type": "email.sent"}'
    signature = _sign(_SECRET, svix_id, stale_timestamp, raw_body)

    assert (
        verify_resend_signature(
            _SECRET, svix_id, stale_timestamp, raw_body, signature, max_age_seconds=300
        )
        is False
    )


def test_future_timestamp_beyond_clock_skew_is_rejected():
    svix_id = "msg_123"
    future_timestamp = str(int(time.time()) + 600)  # 10 minutes in the future
    raw_body = b'{"type": "email.sent"}'
    signature = _sign(_SECRET, svix_id, future_timestamp, raw_body)

    assert verify_resend_signature(_SECRET, svix_id, future_timestamp, raw_body, signature) is False


def test_timestamp_within_small_clock_skew_allowance_is_accepted():
    svix_id = "msg_123"
    slightly_future = str(int(time.time()) + 30)  # within the 60s skew allowance
    raw_body = b'{"type": "email.sent"}'
    signature = _sign(_SECRET, svix_id, slightly_future, raw_body)

    assert verify_resend_signature(_SECRET, svix_id, slightly_future, raw_body, signature) is True
