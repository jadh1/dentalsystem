"""E10 — multi-replica file-claim atomicity for the RVG watch-folder tick.

Two concerns, both found while closing this finding:

1. A failed ``scan_bytes`` call (e.g. the real ``(clinic_id,
   content_hash)`` unique index catching a concurrent-replica double
   insert) used to leave the session's transaction aborted for the rest
   of the batch — one poisoned file silently failed every file after it
   in the same tick, not just itself.
2. Nothing prevented two scheduler replicas from scanning the same
   clinic's watch directory at the same time. A per-clinic Postgres
   advisory lock now makes "only one replica scans this clinic right
   now" structural.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth.models import Clinic
from app.database import async_session_maker
from app.modules.imaging_viewer import _advisory_lock_key, rvg_watch_tick
from app.modules.imaging_viewer.models import RvgImport
from app.modules.imaging_viewer.service import RvgService


@pytest.mark.asyncio
async def test_a_poisoned_file_does_not_abort_the_rest_of_the_batch(
    test_clinic: Clinic,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """``a.dcm`` triggers a real IntegrityError (duplicate (clinic_id,
    content_hash) — exactly what two racing replicas would produce).
    Without the ``db.rollback()`` fix, ``b.dcm`` (a completely unrelated,
    genuinely new file with real identity tags, processed right after it
    in the same session) would ALSO fail — not because of anything wrong
    with it, but because the session's transaction was left aborted."""
    from app.modules.imaging_viewer import service as service_module

    monkeypatch.setattr(
        service_module,
        "extract_identity_tags",
        lambda raw: {
            "PatientID": "DNI-999",
            "PatientName": "Patient^Test",
            "StudyInstanceUID": "1.2.826.0.1.9999.2",
            "Modality": "DX",
        },
    )

    watch = Path(str(tmp_path)) / "watch"
    watch.mkdir()
    (watch / "a.dcm").write_bytes(b"a-bytes")
    (watch / "b.dcm").write_bytes(b"b-bytes")

    existing_hash = hashlib.sha256(b"a-bytes").hexdigest()
    db_session.add(
        RvgImport(
            clinic_id=test_clinic.id,
            filename="a-preexisting.dcm",
            content_hash=existing_hash,
            status="pending",
        )
    )
    await db_session.commit()

    real_scan = RvgService.scan_bytes

    async def conflicting_insert(db, clinic_id, name, raw, retry_failed=False):
        if name == "a.dcm":
            # Simulate what a second, racing replica's own scan_bytes
            # call would hit: an INSERT against a (clinic_id,
            # content_hash) pair that already has a committed row,
            # bypassing this function's own SELECT-then-act check on
            # purpose, to reproduce the real unique-index IntegrityError
            # deterministically instead of needing real thread/process
            # concurrency to land the race.
            db.add(RvgImport(clinic_id=clinic_id, filename=name, content_hash=existing_hash))
            await db.commit()
            raise AssertionError("unreachable — commit above must raise IntegrityError")
        return await real_scan(db, clinic_id, name, raw, retry_failed=retry_failed)

    monkeypatch.setattr(RvgService, "scan_bytes", staticmethod(conflicting_insert))

    counts = await RvgService.scan_watch_dir(db_session, test_clinic.id, str(watch))

    assert counts["failed"] == 1  # a.dcm
    # The real proof: b.dcm must have actually succeeded (a genuinely
    # new row, parked pending a human match decision — not refused),
    # not merely been attempted. Without the rollback fix, b.dcm's own
    # SELECT would raise ``InFailedSqlTransactionError`` and it would
    # read "failed" too, for a reason that has nothing to do with b.dcm
    # itself.
    assert counts["created"] == 1  # b.dcm
    assert counts["pending"] == 1  # b.dcm: real identity tags, no match yet
    assert (watch / "pending").exists()
    assert len(list((watch / "pending").iterdir())) == 1


@pytest.mark.asyncio
async def test_advisory_lock_key_blocks_a_second_holder_until_released() -> None:
    """Direct test of the locking primitive itself: two independent
    connections, same key — the second cannot acquire while the first
    holds it, and can immediately after it's released."""
    clinic_id = uuid4()
    key = _advisory_lock_key(clinic_id)

    async with async_session_maker() as conn_a, async_session_maker() as conn_b:
        got_a = (await conn_a.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key})).scalar()
        assert got_a is True

        got_b = (await conn_b.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key})).scalar()
        assert got_b is False  # a second replica loses the race, does not block

        await conn_a.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})

        got_b_after = (
            await conn_b.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key})
        ).scalar()
        assert got_b_after is True
        await conn_b.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})


@pytest.mark.asyncio
async def test_rvg_watch_tick_skips_a_clinic_already_locked_by_another_replica(
    test_clinic: Clinic,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """End-to-end: hold the clinic's advisory lock on a separate
    connection (simulating another replica's in-flight tick) before
    calling ``rvg_watch_tick`` — the file must be left completely
    untouched (not even scanned), not raced."""
    root = Path(str(tmp_path)) / "rvg_root"
    clinic_dir = root / str(test_clinic.id)
    clinic_dir.mkdir(parents=True)
    (clinic_dir / "contested.dcm").write_bytes(b"contested-bytes")
    monkeypatch.setenv("DENTISFLOW_RVG_WATCH_DIR", str(root))

    key = _advisory_lock_key(test_clinic.id)
    async with async_session_maker() as holder:
        got = (await holder.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": key})).scalar()
        assert got is True

        await rvg_watch_tick()

        await holder.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": key})

    # Untouched: still sitting in the clinic root, never moved to
    # pending/ or processed/, and no RvgImport row was ever created.
    assert (clinic_dir / "contested.dcm").is_file()
    assert not (clinic_dir / "processed").exists()
    assert not (clinic_dir / "pending").exists()
