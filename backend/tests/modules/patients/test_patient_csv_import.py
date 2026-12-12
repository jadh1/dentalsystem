"""patients CSV import: validation, dry-run, commit, endpoint, isolation, duplicates."""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.core.email.encryption import encrypt_password
from app.core.phone import normalize_phone_number_strict
from app.modules.integrations.models import WebhookDelivery, WebhookSubscription
from app.modules.notifications.models import CommunicationMessage
from app.modules.patients.csv_import import (
    CsvImportError,
    find_duplicate_lines,
    import_patients,
    validate_patient_csv,
)
from app.modules.patients.models import Patient, PatientImportLog
from app.modules.patients.service import PatientService

VALID_CSV = (
    "first_name,last_name,phone,email,date_of_birth,do_not_contact,national_id\n"
    "Ana,García,+34600111222,ana@example.com,1990-05-01,no,12345678A\n"
    "Luis,Pérez,,,,,\n"
)

BAD_ROWS_CSV = (
    "first_name,last_name,email,do_not_contact\n"
    ",SinNombre,not-an-email,maybe\n"
    "Bien,Formado,bien@example.com,yes\n"
)


def test_validate_accepts_good_rows_and_reports_bad_ones() -> None:
    valid, errors, total, lines, _detected, _warnings = validate_patient_csv(BAD_ROWS_CSV.encode())
    assert total == 2
    assert len(valid) == 1
    assert valid[0].first_name == "Bien"
    assert valid[0].do_not_contact is True
    assert lines == [3]
    assert len(errors) == 1
    assert errors[0]["row"] == 2


def test_validate_rejects_missing_header_and_bad_encoding() -> None:
    # Unrecognized headers with no column_mapping are no longer a hard
    # rejection (Task 11): the caller gets detected_headers back to
    # drive a mapping UI instead of a 422.
    valid, errors, total, lines, detected, _warnings = validate_patient_csv(
        b"nombre,apellido\nJuan,Perez\n"
    )
    assert detected == ["nombre", "apellido"]
    assert valid == [] and errors == [] and total == 0 and lines == []
    with pytest.raises(CsvImportError):
        validate_patient_csv("first_name,last_name\nJosé,X\n".encode("latin-1"))
    with pytest.raises(CsvImportError):
        validate_patient_csv(b"")
    # Unknown columns are ignored so foreign exports import uncleaned.
    valid, errors, total, _lines, _detected, _warnings = validate_patient_csv(
        b"first_name,last_name,whatever\nAna,Garcia,x\n"
    )
    assert total == 1 and not errors and valid[0].last_name == "Garcia"


def test_validate_sniffs_semicolon_and_spanish_dates() -> None:
    csv_text = "first_name;last_name;date_of_birth\nAna;García;01/05/1990\n".encode()
    valid, errors, total, _lines, _detected, _warnings = validate_patient_csv(csv_text)
    assert total == 1 and not errors
    assert str(valid[0].date_of_birth) == "1990-05-01"
    _valid, bad_errors, _total, _ln, _detected, _warnings = validate_patient_csv(
        b"first_name,last_name,date_of_birth\nAna,X,01.05.1990\n"
    )
    assert len(bad_errors) == 1 and "YYYY-MM-DD" in bad_errors[0]["message"]


@pytest.mark.asyncio
async def test_import_creates_patients_in_clinic(
    test_clinic: Clinic, test_patient: Patient, db_session: AsyncSession
) -> None:
    valid, errors, total, _lines, _detected, _warnings = validate_patient_csv(VALID_CSV.encode())
    assert total == 2 and not errors
    created, skipped = await import_patients(
        db_session, test_clinic.id, valid, allow_duplicates=False, created_by_user_id=uuid4()
    )
    assert len(created) == 2
    assert skipped == 0
    names = sorted(
        (
            await db_session.execute(
                select(Patient.first_name).where(Patient.clinic_id == test_clinic.id)
            )
        )
        .scalars()
        .all()
    )
    assert names == ["Ana", "Luis", "Test"]


@pytest.mark.asyncio
async def test_endpoint_dry_run_writes_nothing_then_commits(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    dry = await client.post(
        "/api/v1/patients/import.csv",
        files={"file": ("patients.csv", VALID_CSV.encode(), "text/csv")},
        headers=auth_headers,
    )
    assert dry.status_code == 200, dry.text
    body = dry.json()["data"]
    assert (body["total"], body["valid"], body["created"]) == (2, 2, 0)
    assert body["errors"] == []

    total_before = (
        await db_session.execute(select(Patient).where(Patient.clinic_id == test_clinic.id))
    ).scalars()
    assert len(list(total_before.all())) == 1  # only the fixture patient

    commit = await client.post(
        "/api/v1/patients/import.csv?dry_run=false",
        files={"file": ("patients.csv", VALID_CSV.encode(), "text/csv")},
        headers=auth_headers,
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["data"]["created"] == 2


@pytest.mark.asyncio
async def test_endpoint_rejects_garbage_csv(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    """A whole-file problem (here: bytes that aren't valid UTF-8) is
    still a hard 422. A file with merely *unrecognized* headers is a
    different case (Task 11) — see
    ``test_endpoint_returns_detected_headers_for_unmapped_file`` below."""
    response = await client.post(
        "/api/v1/patients/import.csv",
        files={"file": ("bad.csv", b"\xff\xfe\xfdgarbage not csv at all", "text/csv")},
        headers=auth_headers,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_endpoint_returns_detected_headers_for_unmapped_file(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    """Task 11: a file whose headers don't match the known columns and
    no column_mapping was supplied is no longer a hard 422 — the server
    hands back detected_headers so the frontend can render a mapping UI
    and retry with column_mapping, instead of a dead-end error."""
    response = await client.post(
        "/api/v1/patients/import.csv",
        files={"file": ("bad.csv", b"no-header-just-text", "text/csv")},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()["data"]
    assert body["detected_headers"] == ["no-header-just-text"]
    assert body["valid"] == 0


@pytest.mark.asyncio
async def test_oversize_upload_422s_not_500s(
    client: AsyncClient, auth_headers: dict, test_clinic: Clinic
) -> None:
    from app.modules.patients.csv_import import MAX_CSV_BYTES

    big = b"first_name,last_name\n" + b"A,B\n" * ((MAX_CSV_BYTES // 4) + 10)
    assert len(big) > MAX_CSV_BYTES
    response = await client.post(
        "/api/v1/patients/import.csv",
        files={"file": ("big.csv", big, "text/csv")},
        headers=auth_headers,
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_duplicates_flagged_and_skipped_unless_allowed(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    # The fixture patient has no national_id/email — give it a matchable id.
    test_patient.national_id = "99999999Z"
    await db_session.commit()
    dup_csv = b"first_name,last_name,national_id\nAna,Garcia,99999999Z\nLuis,Perez,\n"

    dry = await client.post(
        "/api/v1/patients/import.csv",
        files={"file": ("dup.csv", dup_csv, "text/csv")},
        headers=auth_headers,
    )
    assert dry.status_code == 200, dry.text
    body = dry.json()["data"]
    assert len(body["duplicates"]) == 1
    assert body["duplicates"][0]["row"] == 2
    assert body["duplicates"][0]["matched_on"] == "national_id"

    commit = await client.post(
        "/api/v1/patients/import.csv?dry_run=false",
        files={"file": ("dup.csv", dup_csv, "text/csv")},
        headers=auth_headers,
    )
    assert commit.status_code == 200, commit.text
    assert commit.json()["data"]["created"] == 1
    assert commit.json()["data"]["skipped"] == 1

    forced = await client.post(
        "/api/v1/patients/import.csv?dry_run=false&allow_duplicates=true",
        files={"file": ("dup.csv", dup_csv, "text/csv")},
        headers=auth_headers,
    )
    assert forced.status_code == 200, forced.text
    assert forced.json()["data"]["created"] == 2


@pytest.mark.asyncio
async def test_intra_file_duplicates_flagged(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
) -> None:
    """Two rows sharing a national_id are the same person regardless of
    differing names — the national_id tier is a veto, not a name match.
    The in-file repeat is judged by the exact same predicate as a
    database match, so it reports the real tier (``"national_id"``),
    not a separate ``"same_file"`` label — that weaker rule is gone
    (Task 7's deliberate correction)."""
    twin_csv = b"first_name,last_name,national_id\nAna,Garcia,11111111H\nEva,Lopez,11111111H\n"
    dry = await client.post(
        "/api/v1/patients/import.csv",
        files={"file": ("twins.csv", twin_csv, "text/csv")},
        headers=auth_headers,
    )
    assert dry.status_code == 200, dry.text
    body = dry.json()["data"]
    assert len(body["duplicates"]) == 1
    assert body["duplicates"][0]["row"] == 3
    assert body["duplicates"][0]["matched_on"] == "national_id"
    assert body["duplicates"][0]["patient_id"] is None  # repeats an earlier row, not a DB row


@pytest.mark.asyncio
async def test_duplicates_match_regardless_of_case(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    test_patient: Patient,
    db_session: AsyncSession,
) -> None:
    """An export rarely keeps the case the clinic typed: ``Ana.Garcia@…``
    against ``ana.garcia@…``, or a DNI letter in lower case. Search
    already ignores case (``ilike``); the duplicate check must too, or
    the import creates the same patient twice and says nothing."""
    from datetime import date

    test_patient.email = "Ana.Garcia@example.com"
    test_patient.date_of_birth = date(1990, 5, 1)
    test_patient.national_id = "12345678Z"
    await db_session.commit()
    csv_bytes = (
        b"first_name,last_name,email,date_of_birth,national_id\n"
        b"Ana,Garcia,ana.garcia@example.com,1990-05-01,\n"
        b"Ana,Garcia,,,12345678z\n"
    )

    dry = await client.post(
        "/api/v1/patients/import.csv",
        files={"file": ("case.csv", csv_bytes, "text/csv")},
        headers=auth_headers,
    )
    assert dry.status_code == 200, dry.text
    duplicates = {d["row"]: d for d in dry.json()["data"]["duplicates"]}
    assert duplicates[2]["matched_on"] == "email+date_of_birth"
    assert duplicates[2]["patient_id"] == str(test_patient.id)
    assert duplicates[3]["matched_on"] == "national_id"
    assert duplicates[3]["patient_id"] == str(test_patient.id)


@pytest.mark.asyncio
async def test_intra_file_duplicates_match_regardless_of_case(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
) -> None:
    twin_csv = (
        b"first_name,last_name,email,date_of_birth,national_id\n"
        b"Ana,Garcia,,,11111111H\n"
        b"Ana,Garcia,,,11111111h\n"
        b"Eva,Lopez,Eva@example.com,1985-01-02,\n"
        b"Eva,Lopez,eva@example.com,1985-01-02,\n"
    )
    dry = await client.post(
        "/api/v1/patients/import.csv",
        files={"file": ("twins.csv", twin_csv, "text/csv")},
        headers=auth_headers,
    )
    assert dry.status_code == 200, dry.text
    rows = sorted((d["row"], d["matched_on"]) for d in dry.json()["data"]["duplicates"])
    assert rows == [(3, "national_id"), (5, "email+date_of_birth")]


# --- Task 7: full-name column, strict phone normalization, the one
# authoritative duplicate check (same predicate for in-file and DB
# matches), and silent per-row suppression on commit. --------------------


def test_full_name_column_splits_into_first_and_last() -> None:
    content = b"full_name,phone\nAna Garcia,+34600111222\n"
    valid, errors, total, lines, _detected, _warnings = validate_patient_csv(
        content, clinic_country="LB"
    )
    assert not errors
    assert valid[0].first_name == "Ana"
    assert valid[0].last_name == "Garcia"


def test_full_name_single_word_uses_placeholder_last_name() -> None:
    content = b"full_name,phone\nMadonna,+34600111222\n"
    valid, errors, total, lines, _detected, _warnings = validate_patient_csv(
        content, clinic_country="LB"
    )
    assert not errors
    assert valid[0].first_name == "Madonna"
    assert valid[0].last_name == "—"  # same placeholder migration_import uses


def test_phone_normalized_at_ingest_using_clinic_country() -> None:
    content = b"first_name,last_name,phone\nAna,Garcia,03123456\n"
    valid, *_ = validate_patient_csv(content, clinic_country="LB")
    assert valid[0].phone == normalize_phone_number_strict("03123456", "LB")


def test_unnormalizable_phone_is_a_row_error_not_a_stored_guess() -> None:
    content = b"first_name,last_name,phone\nAna,Garcia,not-a-number\n"
    valid, errors, total, lines, _detected, _warnings = validate_patient_csv(
        content, clinic_country="LB"
    )
    assert valid == []
    assert len(errors) == 1
    assert "phone" in errors[0]["message"].lower()


@pytest.mark.asyncio
async def test_intra_file_phone_and_name_repeat_uses_the_same_rule_as_database_matching(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """Two rows in the same file sharing phone+name must be caught by the
    exact same tier the database check uses — not a separate, weaker
    national_id/email-only same-file rule."""
    content = b"first_name,last_name,phone\nAna,Garcia,+34600111222\nAna,Garcia,+34600111222\n"
    valid, errors, total, lines, _detected, _warnings = validate_patient_csv(
        content, clinic_country="LB"
    )
    assert not errors
    duplicates = await find_duplicate_lines(
        db_session, test_clinic.id, valid, lines, default_country="LB"
    )
    assert len(duplicates) == 1
    assert duplicates[0]["matched_on"] == "phone+name"
    assert duplicates[0]["patient_id"] is None  # repeats an earlier row, not a database row


@pytest.mark.asyncio
async def test_dry_run_and_commit_agree_on_the_same_duplicate(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """The exact scenario Global Constraints forbids drifting apart on:
    one call to the shared matcher, used by both phases."""
    await PatientService.create_patient(
        db_session,
        test_clinic.id,
        {"first_name": "Ana", "last_name": "Garcia", "phone": "+34600111222"},
    )
    content = b"first_name,last_name,phone\nAna,Garcia,+34600111222\n"
    valid, errors, total, lines, _detected, _warnings = validate_patient_csv(
        content, clinic_country="LB"
    )
    assert not errors
    duplicates = await find_duplicate_lines(
        db_session, test_clinic.id, valid, lines, default_country="LB"
    )
    assert duplicates[0]["matched_on"] == "phone+name"
    created, skipped = await import_patients(
        db_session, test_clinic.id, valid, allow_duplicates=False, created_by_user_id=uuid4()
    )
    assert created == []
    assert skipped == 1  # create_patient's own check skipped it, not a pre-filter


@pytest.mark.asyncio
async def test_import_never_queues_notifications_or_webhooks(
    db_session: AsyncSession, test_clinic: Clinic
) -> None:
    """A bulk CSV import must never fan out welcome messages or webhook
    deliveries per row — same policy as a full-practice migration
    (``migration_import``). An active subscription listening for
    ``patient.created`` proves suppression is actually happening, not
    just that nothing was configured to fire in the first place."""
    db_session.add(
        WebhookSubscription(
            clinic_id=test_clinic.id,
            target_url="https://example.com/hook",
            event_types=["patient.created"],
            secret_encrypted=encrypt_password("whsec"),
        )
    )
    await db_session.flush()

    content = b"first_name,last_name,phone\n" + b"\n".join(
        f"P{i},Test,70{i:06d}".encode() for i in range(1000)
    )
    content += b"\n"
    valid, errors, total, lines, _detected, _warnings = validate_patient_csv(
        content, clinic_country="LB"
    )
    assert not errors
    assert len(valid) == 1000
    created, skipped = await import_patients(
        db_session, test_clinic.id, valid, allow_duplicates=False, created_by_user_id=uuid4()
    )
    assert len(created) == 1000
    assert skipped == 0
    assert (await db_session.execute(select(CommunicationMessage))).scalars().all() == []
    assert (await db_session.execute(select(WebhookDelivery))).scalars().all() == []


# --- Task 11: server-side column mapping -------------------------------


def test_unmapped_headers_return_detected_headers_and_no_rows() -> None:
    content = b"Name,Phone\nAna Garcia,+34600111222\n"
    valid, errors, total, lines, detected, _warnings = validate_patient_csv(
        content, clinic_country="LB"
    )
    assert detected == ["Name", "Phone"]
    assert valid == []
    assert errors == []


def test_column_mapping_renames_headers_before_validation() -> None:
    content = b"Name,Phone\nAna Garcia,+34600111222\n"
    valid, errors, total, lines, detected, _warnings = validate_patient_csv(
        content,
        clinic_country="LB",
        column_mapping={"Name": "full_name", "Phone": "phone"},
    )
    assert detected is None
    assert not errors
    assert valid[0].first_name == "Ana"


def test_column_mapping_rejects_two_source_columns_aimed_at_the_same_target() -> None:
    """Prevents a silent overwrite: 'Phone1'->phone and 'Phone2'->phone
    would otherwise let whichever header csv.DictReader iterates last
    quietly win, discarding the other column's data with no signal."""
    content = b"Phone1,Phone2\n+34600111222,+34699888777\n"
    with pytest.raises(CsvImportError, match="Phone1.*Phone2|Phone2.*Phone1"):
        validate_patient_csv(
            content,
            clinic_country="LB",
            column_mapping={"Phone1": "phone", "Phone2": "phone"},
        )


def test_column_mapping_rejects_an_unrecognized_target_field() -> None:
    content = b"Name\nAna Garcia\n"
    with pytest.raises(CsvImportError, match="not_a_real_field"):
        validate_patient_csv(
            content, clinic_country="LB", column_mapping={"Name": "not_a_real_field"}
        )


def test_column_mapping_that_still_leaves_required_columns_missing_still_raises() -> None:
    """A mapping is validated and applied, but it must still resolve to
    first_name+last_name (or full_name) once applied — this is NOT the
    same case as "no mapping attempted at all" (which returns
    detected_headers instead). A valid-but-insufficient mapping (here:
    'nombre' mapped to 'email', leaving no name field at all) must
    still hard-raise, never silently fall back into the
    detected_headers early-return."""
    content = b"nombre,apellido\nJuan,Perez\n"
    with pytest.raises(CsvImportError, match="missing required columns"):
        validate_patient_csv(content, clinic_country="LB", column_mapping={"nombre": "email"})


# --- PatientImportLog (Task 8) ------------------------------------------


@pytest.mark.asyncio
async def test_commit_writes_an_import_log_row(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    db_session: AsyncSession,
) -> None:
    response = await client.post(
        "/api/v1/patients/import.csv?dry_run=false",
        files={"file": ("patients.csv", VALID_CSV.encode(), "text/csv")},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    rows = (await db_session.execute(select(PatientImportLog))).scalars().all()
    assert len(rows) == 1
    assert rows[0].source == "csv"
    assert rows[0].clinic_id == test_clinic.id
    assert rows[0].created_count == 2
    assert rows[0].skipped_count == 0
    assert rows[0].error_count == 0
    assert rows[0].total_rows == 2


@pytest.mark.asyncio
async def test_dry_run_does_not_write_a_log_row(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    db_session: AsyncSession,
) -> None:
    response = await client.post(
        "/api/v1/patients/import.csv",
        files={"file": ("patients.csv", VALID_CSV.encode(), "text/csv")},
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    rows = (await db_session.execute(select(PatientImportLog))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_import_history_endpoint_returns_newest_first(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    db_session: AsyncSession,
) -> None:
    first = await client.post(
        "/api/v1/patients/import.csv?dry_run=false",
        files={"file": ("patients.csv", VALID_CSV.encode(), "text/csv")},
        headers=auth_headers,
    )
    assert first.status_code == 200, first.text

    second_csv = "first_name,last_name\nOtro,Paciente\n"
    second = await client.post(
        "/api/v1/patients/import.csv?dry_run=false",
        files={"file": ("patients2.csv", second_csv.encode(), "text/csv")},
        headers=auth_headers,
    )
    assert second.status_code == 200, second.text

    response = await client.get("/api/v1/patients/import.csv/history", headers=auth_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 2
    assert len(body["data"]) == 2
    # Newest first: the second commit (1 created) must precede the first
    # (2 created).
    assert body["data"][0]["created_count"] == 1
    assert body["data"][1]["created_count"] == 2


@pytest.mark.asyncio
async def test_a_mid_batch_failure_rolls_back_both_patients_and_the_log_row(
    client: AsyncClient,
    auth_headers: dict,
    test_clinic: Clinic,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transactional consistency: the created patients and the
    PatientImportLog row for one request must commit together or not at
    all — an unexpected failure partway through must never leave a
    PatientImportLog claiming N created while fewer than N (or a
    different N) are actually visible in Patient."""
    from app.modules.patients import service as patients_service

    calls = {"n": 0}
    original = patients_service.PatientService.create_patient

    async def _fail_on_third_row(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("simulated mid-batch failure")
        return await original(*args, **kwargs)

    monkeypatch.setattr(patients_service.PatientService, "create_patient", _fail_on_third_row)

    content = "first_name,last_name\n" + "\n".join(f"P{i},Test" for i in range(5)) + "\n"

    # get_db rolls back the real request's session on any unhandled
    # exception (confirmed directly in app/database.py) and main.py's
    # app-level Exception handler answers a clean 500 in production —
    # but this test's ``client`` fixture shares one bare session across
    # requests via an override with no try/except of its own (see
    # tests/conftest.py's ``override_get_db``), and Starlette's
    # ServerErrorMiddleware re-raises after sending its response, which
    # this harness's ASGITransport (raise_app_exceptions=True, the
    # default) propagates straight to the caller instead of handing
    # back a response object. Same precedent as
    # test_budget_acceptance_rolls_back_when_the_plan_cannot_activate in
    # test_plan_budget_lifecycle.py: catch the real exception here, then
    # roll back the shared session explicitly before asserting on it.
    with pytest.raises(RuntimeError, match="simulated mid-batch failure"):
        await client.post(
            "/api/v1/patients/import.csv?dry_run=false",
            files={"file": ("patients.csv", content.encode(), "text/csv")},
            headers=auth_headers,
        )

    await db_session.rollback()
    assert (
        await db_session.execute(select(Patient).where(Patient.first_name.like("P%")))
    ).scalars().all() == []
    assert (await db_session.execute(select(PatientImportLog))).scalars().all() == []
