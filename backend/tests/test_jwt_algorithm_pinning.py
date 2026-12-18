"""Every ``jwt.decode()`` call site must pin ``algorithms=`` explicitly (SA-3).

CVE-2026-85394 / PYSEC-2026-4298 (python-jose, the ``ecdsa`` library
transitively, see SA-2/the master ledger) is an algorithm-confusion
attack: a verifier that accepts whatever ``alg`` header the token
itself claims can be tricked into verifying an HS256-signed token
against an RS/EC *public* key treated as an HMAC secret (the public
key is, after all, public). Every current call site already pins
``algorithms=["HS256"]`` or the equivalent constant — this test is the
structural guard that stops a *future* call site from omitting it and
silently reopening the same class of bug, independent of whether the
underlying library vulnerability itself is ever patched upstream.

Kept deliberately library-agnostic (``jwt.decode(`` by name, not an
import check) — swapping ``python-jose`` for ``PyJWT`` someday must
not blind this guard, since both expose the same unsafe default.
"""

from __future__ import annotations

import re
from pathlib import Path

import jwt
import pytest

APP_ROOT = Path(__file__).resolve().parents[1] / "app"

_DECODE_CALL = re.compile(r"\bjwt\.decode\(")


def _call_sites() -> list[tuple[Path, int, str]]:
    """``(file, line_no, window)`` for every ``jwt.decode(`` call, where
    ``window`` is that line plus the next few — enough to see
    ``algorithms=`` on a call that wraps, without needing a real
    paren-balancing parser for what is, in practice, always a short,
    single-statement call."""
    sites = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        lines = path.read_text().splitlines()
        for i, line in enumerate(lines):
            if _DECODE_CALL.search(line):
                window = "\n".join(lines[i : i + 6])
                sites.append((path, i + 1, window))
    return sites


def test_every_jwt_decode_call_pins_algorithms() -> None:
    offenders = [
        f"{path.relative_to(APP_ROOT.parent)}:{line_no}"
        for path, line_no, window in _call_sites()
        if "algorithms=" not in window
    ]
    assert offenders == [], (
        "These jwt.decode() call sites don't pin algorithms= explicitly, which "
        "allows algorithm-confusion attacks (CVE-2026-85394 / PYSEC-2026-4298 — "
        "see master ledger, SA-2/SA-3):\n  "
        + "\n  ".join(offenders)
        + '\nPin the expected algorithm(s), e.g. algorithms=["HS256"].'
    )


def test_this_guard_actually_has_call_sites_to_check() -> None:
    """A guard that silently stops finding anything to check is a guard
    that stopped checking anything — fail loudly instead (mirrors the
    "legacy allowlist is not stale" pattern in test_migration_depends_on.py)."""
    assert len(_call_sites()) >= 4


# GitHub #43 (DF-42, AUD-010): the structural check above only proves the
# literal text "algorithms=" appears near a jwt.decode() call — it says
# nothing about which value is actually passed, or whether that value is
# ever enforced at runtime (a call site could pin
# ``algorithms=["HS256", "none"]`` or read the list from attacker-
# controlled input and still satisfy the regex). These tests exercise
# the real, shared trust anchor every call site pins to
# (``settings.ALGORITHM`` == "HS256") through ``core.auth.service``'s
# own ``decode_token``/token-issuing functions, proving the policy is
# actually enforced, not merely textually present.
class TestAlgorithmPolicyIsActuallyEnforced:
    def test_a_token_signed_with_the_real_secret_and_algorithm_decodes(self) -> None:
        from app.config import settings
        from app.core.auth.service import decode_token

        token = jwt.encode({"sub": "user-1"}, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
        assert decode_token(token)["sub"] == "user-1"

    def test_a_token_signed_with_a_different_algorithm_is_rejected(self) -> None:
        """The core of the algorithm-confusion attack this guard exists
        for: a token whose own ``alg`` header claims something other
        than the pinned policy must never verify, even against the
        correct secret."""
        from app.config import settings
        from app.core.auth.service import decode_token

        assert settings.ALGORITHM == "HS256"
        token = jwt.encode({"sub": "user-1"}, settings.SECRET_KEY, algorithm="HS384")
        with pytest.raises(jwt.InvalidAlgorithmError):
            decode_token(token)

    def test_the_none_algorithm_attack_is_rejected(self) -> None:
        """The classic JWT bypass: a token with ``alg: none`` and no
        signature at all. Encoding it doesn't require knowing any
        secret — if a verifier ever accepted it, every token in this
        app could be forged. ``decode_token`` must reject it exactly
        like any other disallowed algorithm."""
        from app.core.auth.service import decode_token

        forged = jwt.encode({"sub": "attacker", "is_admin": True}, "", algorithm="none")
        with pytest.raises(jwt.InvalidAlgorithmError):
            decode_token(forged)

    def test_a_token_signed_with_the_wrong_secret_is_rejected(self) -> None:
        """Pinning the algorithm alone isn't the whole policy — the
        secret must verify too. Guards against a regression that
        swaps out ``settings.SECRET_KEY`` for something derived from
        attacker-reachable input."""
        from app.config import settings
        from app.core.auth.service import decode_token

        token = jwt.encode(
            {"sub": "user-1"},
            "wrong-secret-wrong-secret-wrong-secret",
            algorithm=settings.ALGORITHM,
        )
        with pytest.raises(jwt.InvalidSignatureError):
            decode_token(token)
