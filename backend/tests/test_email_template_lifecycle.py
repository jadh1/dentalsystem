"""GitHub #155: draft/published/archived lifecycle, version history,
new/duplicate, custom-template variable schema, and the explicit
manual-send-by-id path.
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.modules.notifications.service import NotificationService

TEMPLATES_URL = "/api/v1/notifications/templates"


# ============================================================================
# Service-layer: draft lifecycle, custom variable schema, duplicate,
# publish, archive, version history
# ============================================================================


@pytest.mark.asyncio
async def test_create_template_defaults_to_published_unchanged_from_before(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """The existing "override a system template" flow must keep creating
    a live row immediately -- #155 must not regress this."""
    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "welcome",
            "locale": "en",
            "subject": "Welcome {{ patient_name }}",
            "body_html": "<p>Welcome {{ patient_name }} to {{ clinic_name }}</p>",
        },
    )
    assert template.status == "published"
    resolved = await NotificationService.get_template(db_session, test_clinic.id, "welcome", "en")
    assert resolved is not None
    assert resolved.id == template.id


@pytest.mark.asyncio
async def test_create_template_as_draft_is_not_resolved_at_send_time(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """A draft -- even a brand-new custom key with no file fallback at
    all -- must never be picked up for a real send."""
    await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_birthday_wish",
            "locale": "en",
            "status": "draft",
            "subject": "Happy birthday!",
            "body_html": "<p>Happy birthday, {{ patient_name }}!</p>",
            "required_variables": ["patient_name"],
        },
    )
    resolved = await NotificationService.get_template(
        db_session, test_clinic.id, "custom_birthday_wish", "en"
    )
    assert resolved is None


@pytest.mark.asyncio
async def test_create_template_as_draft_skips_activation_validation(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Authoring a draft must not require fully valid content yet -- a
    custom key referencing a variable outside its own (still-empty)
    declared schema must not block *creating* the draft."""
    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_incomplete",
            "locale": "en",
            "status": "draft",
            "subject": "Hi {{ patient_name }}",
            "body_html": "<p>Hi {{ patient_name }}</p>",
            "required_variables": [],  # deliberately doesn't declare patient_name yet
        },
    )
    assert template.status == "draft"


@pytest.mark.asyncio
async def test_publish_enforces_custom_variable_schema(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """The typed, AST-based check (GitHub #155's own acceptance
    criteria: "not substring checks alone") -- a custom template
    referencing a variable outside its declared schema must fail to
    publish."""
    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_incomplete2",
            "locale": "en",
            "status": "draft",
            "subject": "Hi {{ patient_name }}",
            "body_html": "<p>Hi {{ patient_name }}</p>",
            "required_variables": [],
        },
    )
    with pytest.raises(ValueError, match="undeclared variable"):
        await NotificationService.publish_template(db_session, test_clinic.id, template)


@pytest.mark.asyncio
async def test_publish_succeeds_once_the_schema_declares_every_referenced_variable(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_complete",
            "locale": "en",
            "status": "draft",
            "subject": "Hi {{ patient_name }}",
            "body_html": "<p>Hi {{ patient_name }}</p>",
            "required_variables": ["patient_name"],
        },
    )
    published = await NotificationService.publish_template(db_session, test_clinic.id, template)
    assert published.status == "published"
    resolved = await NotificationService.get_template(
        db_session, test_clinic.id, "custom_complete", "en"
    )
    assert resolved is not None
    assert resolved.id == template.id


@pytest.mark.asyncio
async def test_catalog_key_override_still_uses_the_file_based_substring_check(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """A catalog key (e.g. "welcome") must keep using the existing
    file-derived required_variables check, not the new custom-schema
    check -- the two are mutually exclusive by construction."""
    missing_before = NotificationService.validate_required_variables(
        "welcome", "en", "<p>hello</p>", "hi"
    )
    # Whatever the real file requires, deleting the reference must surface
    # as "missing" via the substring check, independent of required_variables.
    if missing_before:
        with pytest.raises(ValueError, match="missing required variable"):
            await NotificationService.create_template(
                db_session,
                test_clinic.id,
                {
                    "template_key": "welcome",
                    "locale": "en",
                    "subject": "hi",
                    "body_html": "<p>hello</p>",
                },
            )


@pytest.mark.asyncio
async def test_duplicate_requires_a_different_key_or_locale(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    source = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_dup_source",
            "locale": "en",
            "subject": "S",
            "body_html": "<p>S</p>",
        },
    )
    with pytest.raises(ValueError):
        await NotificationService.duplicate_template(db_session, test_clinic.id, source)
    with pytest.raises(ValueError):
        await NotificationService.duplicate_template(
            db_session,
            test_clinic.id,
            source,
            new_template_key="custom_dup_source",
            new_locale="en",
        )


@pytest.mark.asyncio
async def test_duplicate_copies_content_as_a_new_draft(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    source = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_dup_source2",
            "locale": "en",
            "status": "published",
            "subject": "Original subject",
            "body_html": "<p>Original {{ patient_name }}</p>",
            "required_variables": ["patient_name"],
        },
    )
    duplicate = await NotificationService.duplicate_template(
        db_session, test_clinic.id, source, new_locale="fr"
    )
    assert duplicate.id != source.id
    assert duplicate.status == "draft"  # never an instant republish of the source's own status
    assert duplicate.subject == source.subject
    assert duplicate.body_html == source.body_html
    assert duplicate.required_variables == source.required_variables
    assert duplicate.template_key == source.template_key
    assert duplicate.locale == "fr"


@pytest.mark.asyncio
async def test_archive_warns_when_a_custom_key_has_no_other_fallback(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_lonely",
            "locale": "en",
            "status": "published",
            "subject": "S",
            "body_html": "<p>S</p>",
        },
    )
    with pytest.raises(ValueError, match="force"):
        await NotificationService.archive_template(
            db_session, test_clinic.id, template, force=False
        )
    # force=True proceeds despite the warning
    archived = await NotificationService.archive_template(
        db_session, test_clinic.id, template, force=True
    )
    assert archived.status == "archived"


@pytest.mark.asyncio
async def test_archive_does_not_warn_for_a_catalog_key_with_a_file_fallback(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """A catalog key always has the file-based default to fall back to
    -- archiving a clinic's own override of it is harmless."""
    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "welcome",
            "locale": "fr",
            "subject": "S",
            "body_html": "<p>{{ patient_name }} {{ clinic_name }}</p>",
        },
    )
    archived = await NotificationService.archive_template(
        db_session, test_clinic.id, template, force=False
    )
    assert archived.status == "archived"


@pytest.mark.asyncio
async def test_archived_template_is_not_resolved_at_send_time(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "welcome",
            "locale": "en",
            "subject": "S",
            "body_html": "<p>{{ patient_name }} {{ clinic_name }}</p>",
        },
    )
    await NotificationService.archive_template(db_session, test_clinic.id, template, force=True)
    resolved = await NotificationService.get_template(db_session, test_clinic.id, "welcome", "en")
    # Falls through to the system/file default, not this archived override.
    assert resolved is None or resolved.id != template.id


@pytest.mark.asyncio
async def test_update_snapshots_the_pre_change_content_not_the_post_change_content(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_versioned",
            "locale": "en",
            "subject": "V1",
            "body_html": "<p>V1</p>",
        },
    )
    await NotificationService.update_template(
        db_session, template, {"subject": "V2", "body_html": "<p>V2</p>"}
    )
    versions = await NotificationService.list_versions(db_session, test_clinic.id, template)
    # One snapshot from create_template (V1, the initial content) plus one
    # from update_template (also V1 -- the state right before the change
    # to V2 was applied).
    assert len(versions) == 2
    assert all(v.subject == "V1" for v in versions)
    assert template.subject == "V2"  # the live row itself already holds the new content


@pytest.mark.asyncio
async def test_update_with_no_real_content_change_does_not_snapshot(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_nochange",
            "locale": "en",
            "subject": "V1",
            "body_html": "<p>V1</p>",
        },
    )
    await NotificationService.update_template(db_session, template, {"is_active": False})
    versions = await NotificationService.list_versions(db_session, test_clinic.id, template)
    assert len(versions) == 1  # only the initial create-time snapshot


@pytest.mark.asyncio
async def test_restore_version_copies_old_content_back_and_snapshots_the_pre_restore_state(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_restore",
            "locale": "en",
            "subject": "V1",
            "body_html": "<p>V1</p>",
        },
    )
    await NotificationService.update_template(
        db_session, template, {"subject": "V2", "body_html": "<p>V2</p>"}
    )
    versions = await NotificationService.list_versions(db_session, test_clinic.id, template)
    v1_version = next(v for v in versions if v.subject == "V1")

    restored = await NotificationService.restore_version(
        db_session, test_clinic.id, template, v1_version
    )
    assert restored.subject == "V1"

    versions_after = await NotificationService.list_versions(db_session, test_clinic.id, template)
    assert len(versions_after) == 3  # create (V1) + update (V1-before-V2) + restore (V2-before-V1)


@pytest.mark.asyncio
async def test_versions_are_tenant_isolated(db_session: AsyncSession, test_clinic: Clinic) -> None:
    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic 155", tax_id="B99999991", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.commit()

    template = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_isolated",
            "locale": "en",
            "subject": "S",
            "body_html": "<p>S</p>",
        },
    )
    with pytest.raises(LookupError):
        await NotificationService.list_versions(db_session, other_clinic.id, template)


# ============================================================================
# Router / HTTP contract: full CRUD + lifecycle + RBAC + tenant isolation
# ============================================================================


@pytest.mark.asyncio
async def test_create_new_template_via_api_defaults_to_draft_when_requested(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    response = await client.post(
        TEMPLATES_URL,
        json={
            "template_key": "custom_api_new",
            "locale": "en",
            "status": "draft",
            "subject": "Hi {{ patient_name }}",
            "body_html": "<p>Hi {{ patient_name }}</p>",
            "required_variables": ["patient_name"],
        },
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["status"] == "draft"
    assert data["required_variables"] == ["patient_name"]


@pytest.mark.asyncio
async def test_duplicate_endpoint(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    created = await client.post(
        TEMPLATES_URL,
        json={
            "template_key": "custom_api_dup",
            "locale": "en",
            "subject": "S",
            "body_html": "<p>S</p>",
        },
        headers=auth_headers,
    )
    template_id = created.json()["data"]["id"]

    response = await client.post(
        f"{TEMPLATES_URL}/{template_id}/duplicate",
        json={"new_locale": "fr"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["locale"] == "fr"
    assert data["status"] == "draft"
    assert data["id"] != template_id


@pytest.mark.asyncio
async def test_publish_endpoint_validates_before_publishing(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    created = await client.post(
        TEMPLATES_URL,
        json={
            "template_key": "custom_api_publish",
            "locale": "en",
            "status": "draft",
            "subject": "Hi {{ patient_name }}",
            "body_html": "<p>Hi {{ patient_name }}</p>",
            "required_variables": [],
        },
        headers=auth_headers,
    )
    template_id = created.json()["data"]["id"]

    bad = await client.post(f"{TEMPLATES_URL}/{template_id}/publish", headers=auth_headers)
    assert bad.status_code == 400

    await client.put(
        f"{TEMPLATES_URL}/{template_id}",
        json={"required_variables": ["patient_name"]},
        headers=auth_headers,
    )
    ok = await client.post(f"{TEMPLATES_URL}/{template_id}/publish", headers=auth_headers)
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["status"] == "published"


@pytest.mark.asyncio
async def test_archive_endpoint_requires_force_for_a_lonely_custom_template(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    created = await client.post(
        TEMPLATES_URL,
        json={
            "template_key": "custom_api_archive",
            "locale": "en",
            "subject": "S",
            "body_html": "<p>S</p>",
        },
        headers=auth_headers,
    )
    template_id = created.json()["data"]["id"]

    bad = await client.post(f"{TEMPLATES_URL}/{template_id}/archive", json={}, headers=auth_headers)
    assert bad.status_code == 422

    ok = await client.post(
        f"{TEMPLATES_URL}/{template_id}/archive", json={"force": True}, headers=auth_headers
    )
    assert ok.status_code == 200
    assert ok.json()["data"]["status"] == "archived"


@pytest.mark.asyncio
async def test_versions_endpoint_lists_history(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    created = await client.post(
        TEMPLATES_URL,
        json={
            "template_key": "custom_api_versions",
            "locale": "en",
            "subject": "V1",
            "body_html": "<p>V1</p>",
        },
        headers=auth_headers,
    )
    template_id = created.json()["data"]["id"]
    await client.put(
        f"{TEMPLATES_URL}/{template_id}",
        json={"subject": "V2", "body_html": "<p>V2</p>"},
        headers=auth_headers,
    )

    response = await client.get(f"{TEMPLATES_URL}/{template_id}/versions", headers=auth_headers)
    assert response.status_code == 200
    versions = response.json()["data"]
    assert len(versions) == 2

    restore = await client.post(
        f"{TEMPLATES_URL}/{template_id}/versions/{versions[-1]['id']}/restore",
        headers=auth_headers,
    )
    assert restore.status_code == 200
    assert restore.json()["data"]["subject"] == "V1"


@pytest.mark.asyncio
async def test_lifecycle_endpoints_enforce_tenant_isolation(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic: Clinic
) -> None:
    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic 155b", tax_id="B99999992", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.commit()
    foreign = await NotificationService.create_template(
        db_session,
        other_clinic.id,
        {"template_key": "custom_foreign", "locale": "en", "subject": "S", "body_html": "<p>S</p>"},
    )

    # get_template_by_id's own query ((clinic_id == ctx.clinic_id) | clinic_id IS NULL)
    # structurally excludes another clinic's non-null row -- it never
    # resolves at all, so every lifecycle endpoint 404s here (same
    # pre-existing shape as update_template/delete_template), not 403.
    # Never leaking that the template exists under another tenant.
    for path in (
        f"{TEMPLATES_URL}/{foreign.id}/publish",
        f"{TEMPLATES_URL}/{foreign.id}/archive",
    ):
        response = await client.post(path, json={}, headers=auth_headers)
        assert response.status_code == 404, (path, response.text)

    response = await client.post(
        f"{TEMPLATES_URL}/{foreign.id}/duplicate", json={}, headers=auth_headers
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_send_to_patient_rejects_an_unpublished_draft(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
    test_clinic: Clinic,
    test_patient,
) -> None:
    created = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_send_draft",
            "locale": "en",
            "status": "draft",
            "subject": "S",
            "body_html": "<p>S</p>",
        },
    )
    response = await client.post(
        f"{TEMPLATES_URL}/{created.id}/send-to-patient",
        json={"patient_id": str(test_patient.id)},
        headers=auth_headers,
    )
    assert response.status_code == 400


@pytest.mark.asyncio
async def test_send_to_patient_enqueues_through_the_real_gateway(
    client: AsyncClient,
    auth_headers: dict,
    db_session: AsyncSession,
    test_clinic: Clinic,
    test_patient,
) -> None:
    """The explicit manual-use path (GitHub #155) -- the only way to
    reach a custom template at all, since the existing /send endpoint's
    notification_type enum can never include a custom key."""
    created = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_send_ok",
            "locale": "en",
            "status": "published",
            "subject": "Hi {{ patient_name }}",
            "body_html": "<p>Hi {{ patient_name }}</p>",
            "required_variables": ["patient_name"],
        },
    )
    response = await client.post(
        f"{TEMPLATES_URL}/{created.id}/send-to-patient",
        json={"patient_id": str(test_patient.id)},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["success"] is True

    from app.modules.notifications.models import CommunicationMessage

    row = (
        await db_session.execute(
            select(CommunicationMessage).where(CommunicationMessage.id == data["log_id"])
        )
    ).scalar_one()
    assert row.template_key == "custom_send_ok"
    assert row.channel == "email"
    assert row.to_address == test_patient.email


@pytest.mark.asyncio
async def test_send_to_patient_enforces_tenant_isolation_on_the_patient(
    client: AsyncClient, auth_headers: dict, db_session: AsyncSession, test_clinic: Clinic
) -> None:
    other_clinic = Clinic(
        id=uuid4(), name="Other Clinic 155c", tax_id="B99999993", address={}, settings={}
    )
    db_session.add(other_clinic)
    await db_session.commit()

    from app.modules.patients.models import Patient

    foreign_patient = Patient(
        id=uuid4(),
        clinic_id=other_clinic.id,
        first_name="Foreign",
        last_name="Patient",
        email="foreign@example.com",
    )
    db_session.add(foreign_patient)
    await db_session.commit()

    created = await NotificationService.create_template(
        db_session,
        test_clinic.id,
        {
            "template_key": "custom_send_tenant",
            "locale": "en",
            "status": "published",
            "subject": "S",
            "body_html": "<p>S</p>",
        },
    )
    response = await client.post(
        f"{TEMPLATES_URL}/{created.id}/send-to-patient",
        json={"patient_id": str(foreign_patient.id)},
        headers=auth_headers,
    )
    assert response.status_code == 404
