"""GitHub #155: email template rendering must be safe against a
malicious *template author*, not just malicious interpolated data.

`EmailService._jinja_env` renders both the trusted, file-based system
templates and clinic-authored overrides/custom templates (via
`from_string()`, same Environment instance) -- any account holding
`notifications.templates.write` can already supply `body_html`/
`body_text`/`subject`. A plain `jinja2.Environment` has no defense
against that: a classic SSTI payload walking
`''.__class__.__mro__[1].__subclasses__()` can reach arbitrary Python
objects and execute code the moment the template renders. Confirmed
exploitable before the fix: `SandboxedEnvironment.from_string(PAYLOAD)
.render({})` raised nothing under a plain `Environment` and returned
real subclass names (verified via Jinja2's own API directly, not this
app's code, before touching anything). The fix (service.py) swaps the
one shared Environment for `jinja2.sandbox.SandboxedEnvironment`.
"""

from __future__ import annotations

import pytest
from httpx import AsyncClient

from app.core.auth.models import Clinic

PREVIEW_URL = "/api/v1/notifications/templates/preview"

# Classic Jinja2 sandbox-escape payload: walks the MRO to reach `object`,
# then every loaded subclass -- if this ever renders to a list of real
# class names again, the sandbox has been bypassed.
SSTI_PAYLOAD = "{{ ''.__class__.__mro__[1].__subclasses__() }}"


def test_jinja_environment_is_sandboxed() -> None:
    """Direct, implementation-level proof -- not just one exploit string."""
    from jinja2.sandbox import SandboxedEnvironment

    from app.core.email.service import email_service

    email_service._initialize()
    assert isinstance(email_service._jinja_env, SandboxedEnvironment)


def test_the_classic_mro_subclasses_escape_is_blocked() -> None:
    from jinja2.exceptions import SecurityError

    from app.core.email.service import email_service

    email_service._initialize()
    assert email_service._jinja_env is not None
    with pytest.raises(SecurityError):
        email_service._jinja_env.from_string(SSTI_PAYLOAD).render({})


def test_attribute_access_on_dunder_names_never_leaks_real_objects() -> None:
    """`__globals__`/`__class__`/etc. are the whole attack surface this
    needs to deny -- not just the one specific payload shape above.
    `SandboxedEnvironment`'s actual contract (confirmed directly, not
    assumed): a *single* unsafe attribute access silently substitutes an
    inert `Undefined` rather than raising immediately -- only a further
    operation on that `Undefined` (another attribute, a call, a subscript)
    raises `SecurityError`. Either outcome is safe; what must never happen
    is the real object leaking into the rendered output."""
    from jinja2.exceptions import SecurityError

    from app.core.email.service import email_service

    email_service._initialize()
    assert email_service._jinja_env is not None
    for payload in (
        "{{ ''.__class__ }}",
        "{{ [].__class__.__base__.__subclasses__() }}",
        "{{ request.__init__.__globals__ }}",
    ):
        try:
            rendered = email_service._jinja_env.from_string(payload).render({})
        except SecurityError:
            continue
        assert "class '" not in rendered and "function " not in rendered, (
            f"payload {payload!r} leaked: {rendered!r}"
        )


@pytest.mark.asyncio
async def test_ordinary_variable_and_attribute_access_still_works(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    """The fix must not collaterally break legitimate templates -- plain
    `{{ patient.first_name }}`-style access through the exact same
    preview endpoint, unsandboxed call shape, must keep working."""
    resp = await client.post(
        PREVIEW_URL,
        json={
            "template_key": "welcome",
            "locale": "en",
            "unsaved_html": "<p>Hello {{ patient_name }}</p>",
            "context": {"patient_name": "Ana"},
        },
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert "Hello Ana" in resp.json()["data"]["html"]


@pytest.mark.asyncio
async def test_preview_endpoint_never_leaks_subclass_names_for_a_malicious_unsaved_template(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    """End-to-end through the real, authenticated HTTP surface a clinic
    admin would actually use to author a template -- whatever status
    code results, the response body must never contain a real Python
    class name the payload tried to exfiltrate."""
    resp = await client.post(
        PREVIEW_URL,
        json={
            "template_key": "welcome",
            "locale": "en",
            "unsaved_html": SSTI_PAYLOAD,
        },
        headers=auth_headers,
    )
    assert "<class 'subprocess.Popen'>" not in resp.text
    assert "<class 'os." not in resp.text
    assert resp.status_code != 200 or "class '" not in resp.json()["data"]["html"]
