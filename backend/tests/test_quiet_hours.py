"""Phase 5 "Quiet hours" — deferred (not dropped) sends during the
clinic's configured window.
"""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.modules.notifications.gateway import NotificationGateway, _quiet_hours_resume_at
from app.modules.notifications.service import NotificationService

MADRID = ZoneInfo("Europe/Madrid")


def test_disabled_never_defers():
    assert (
        _quiet_hours_resume_at({"enabled": False}, MADRID, datetime(2026, 1, 1, 22, 0, tzinfo=UTC))
        is None
    )


def test_overnight_window_defers_when_after_start():
    quiet_hours = {"enabled": True, "start": "21:00", "end": "08:00"}
    # 22:00 UTC+1 (Madrid winter) — inside the overnight window.
    now = datetime(2026, 1, 15, 21, 0, tzinfo=UTC)  # 22:00 Madrid
    resume = _quiet_hours_resume_at(quiet_hours, MADRID, now)
    assert resume is not None
    resume_local = resume.astimezone(MADRID)
    assert (resume_local.hour, resume_local.minute) == (8, 0)
    assert resume_local.date() == datetime(2026, 1, 16).date()


def test_overnight_window_defers_when_before_end():
    quiet_hours = {"enabled": True, "start": "21:00", "end": "08:00"}
    now = datetime(2026, 1, 15, 5, 0, tzinfo=UTC)  # 06:00 Madrid, still before 08:00
    resume = _quiet_hours_resume_at(quiet_hours, MADRID, now)
    assert resume is not None
    resume_local = resume.astimezone(MADRID)
    assert (resume_local.hour, resume_local.minute) == (8, 0)
    assert resume_local.date() == datetime(2026, 1, 15).date()


def test_overnight_window_does_not_defer_during_the_day():
    quiet_hours = {"enabled": True, "start": "21:00", "end": "08:00"}
    now = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)  # 13:00 Madrid
    assert _quiet_hours_resume_at(quiet_hours, MADRID, now) is None


def test_same_day_window_defers_only_inside_it():
    quiet_hours = {"enabled": True, "start": "13:00", "end": "15:00"}
    inside = datetime(2026, 1, 15, 13, 0, tzinfo=MADRID)
    outside = datetime(2026, 1, 15, 16, 0, tzinfo=MADRID)
    assert _quiet_hours_resume_at(quiet_hours, MADRID, inside) is not None
    assert _quiet_hours_resume_at(quiet_hours, MADRID, outside) is None


def test_malformed_config_fails_open():
    assert (
        _quiet_hours_resume_at(
            {"enabled": True, "start": "not-a-time", "end": "08:00"}, MADRID, datetime.now(UTC)
        )
        is None
    )
    assert _quiet_hours_resume_at({"enabled": True}, MADRID, datetime.now(UTC)) is None


@pytest.mark.asyncio
async def test_enqueue_defers_next_attempt_during_quiet_hours(db_session, test_patient):
    from app.modules.notifications.models import NotificationTemplate

    db_session.add(
        NotificationTemplate(
            clinic_id=test_patient.clinic_id,
            channel="email",
            template_key="appointment_confirmation",
            locale="es",
            subject="Hola",
            body_html="<p>{{patient_name}}</p>",
            is_system=False,
        )
    )
    await NotificationService.update_clinic_settings(
        db_session,
        test_patient.clinic_id,
        {"quiet_hours": {"enabled": True, "start": "00:00", "end": "23:59"}},
    )

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg is not None
    assert msg.status == "queued"
    assert msg.next_attempt_at > datetime.now(UTC)


@pytest.mark.asyncio
async def test_enqueue_sends_immediately_when_quiet_hours_disabled(db_session, test_patient):
    from app.modules.notifications.models import NotificationTemplate

    db_session.add(
        NotificationTemplate(
            clinic_id=test_patient.clinic_id,
            channel="email",
            template_key="appointment_confirmation",
            locale="es",
            subject="Hola",
            body_html="<p>{{patient_name}}</p>",
            is_system=False,
        )
    )

    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
    )
    assert msg is not None
    assert msg.next_attempt_at <= datetime.now(UTC)


# ============================================================================
# GitHub #52 (DF-51 · B25): explicit scheduled_at
# ============================================================================


@pytest.mark.asyncio
async def test_scheduled_at_in_the_future_sets_next_attempt_at_to_that_exact_time(
    db_session, test_patient
):
    """Independent of quiet hours entirely — the baseline "send later"
    contract. No template row needed: subject resolution only runs for
    message_kind == "template" with no explicit subject, immaterial here."""
    scheduled = datetime(2030, 6, 15, 10, 0, tzinfo=UTC)
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        scheduled_at=scheduled,
    )
    assert msg is not None
    assert msg.status == "queued"
    assert msg.next_attempt_at == scheduled


@pytest.mark.asyncio
async def test_scheduled_at_in_the_past_is_clamped_to_now_not_rejected(db_session, test_patient):
    before = datetime.now(UTC)
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        scheduled_at=datetime(2020, 1, 1, tzinfo=UTC),
    )
    after = datetime.now(UTC)
    assert msg is not None
    assert msg.status == "queued"
    # Clamped to "now", not the literal past value -- must not look like
    # an overdue send waiting on a backlog that never existed.
    assert before <= msg.next_attempt_at <= after


@pytest.mark.asyncio
async def test_naive_scheduled_at_is_treated_as_utc(db_session, test_patient):
    naive = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=1)
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        scheduled_at=naive,
    )
    assert msg is not None
    assert msg.next_attempt_at == naive.replace(tzinfo=UTC)


@pytest.mark.asyncio
async def test_scheduled_at_inside_quiet_hours_defers_to_the_windows_end_on_that_day(
    db_session, test_patient
):
    """The whole point of #52's "evaluate quiet hours against the
    intended dispatch time" requirement: a message scheduled to land
    *inside* a future quiet-hours window must not fire at the scheduled
    instant -- it defers to the end of that window, on that scheduled
    day, exactly like an unscheduled message would if "now" happened to
    fall in the window."""
    await NotificationService.update_clinic_settings(
        db_session,
        test_patient.clinic_id,
        {"quiet_hours": {"enabled": True, "start": "21:00", "end": "08:00"}},
    )
    # 2030-06-15 22:00 Madrid (summer, UTC+2) = 20:00 UTC -- inside the
    # 21:00-08:00 overnight window.
    scheduled = datetime(2030, 6, 15, 22, 0, tzinfo=MADRID)
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        scheduled_at=scheduled,
    )
    assert msg is not None
    assert msg.next_attempt_at > scheduled.astimezone(UTC)
    resume_local = msg.next_attempt_at.astimezone(MADRID)
    assert (resume_local.hour, resume_local.minute) == (8, 0)
    assert resume_local.date() == datetime(2030, 6, 16).date()


@pytest.mark.asyncio
async def test_scheduled_at_outside_quiet_hours_keeps_the_exact_schedule(db_session, test_patient):
    await NotificationService.update_clinic_settings(
        db_session,
        test_patient.clinic_id,
        {"quiet_hours": {"enabled": True, "start": "21:00", "end": "08:00"}},
    )
    # 14:00 Madrid -- well outside the 21:00-08:00 window.
    scheduled = datetime(2030, 6, 15, 14, 0, tzinfo=MADRID)
    msg = await NotificationGateway.enqueue(
        db_session,
        test_patient.clinic_id,
        "appointment_confirmation",
        context={},
        patient_id=test_patient.id,
        to_address=test_patient.email,
        scheduled_at=scheduled,
    )
    assert msg is not None
    assert msg.next_attempt_at == scheduled.astimezone(UTC)
