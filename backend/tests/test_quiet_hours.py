"""Phase 5 "Quiet hours" — deferred (not dropped) sends during the
clinic's configured window.
"""

from datetime import UTC, datetime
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
