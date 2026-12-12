"""SB-1: `/health/detailed` aggregates DB readiness + SB-5 backup status."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_health_is_plain_liveness(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


@pytest.mark.asyncio
async def test_health_ready_checks_the_database(client: AsyncClient) -> None:
    response = await client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


@pytest.mark.asyncio
async def test_detailed_health_reports_no_backup_yet(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("app.cli.db.backup_out_dir", lambda _: tmp_path)

    response = await client.get("/health/detailed")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert body["checks"]["database"]["ok"] is True
    assert body["checks"]["backup"] == {"ok": None, "detail": "no backup has run yet"}


@pytest.mark.asyncio
async def test_detailed_health_reports_a_fresh_backup(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("app.cli.db.backup_out_dir", lambda _: tmp_path)
    (tmp_path / "last_backup_status.json").write_text(
        json.dumps(
            {
                "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "ok": True,
                "detail": "ok",
                "artifacts": ["full_x.dump"],
            }
        )
    )

    response = await client.get("/health/detailed")
    body = response.json()["checks"]["backup"]
    assert body["ok"] is True
    assert body["stale"] is False


@pytest.mark.asyncio
async def test_detailed_health_flags_a_stale_backup(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("app.cli.db.backup_out_dir", lambda _: tmp_path)
    stale_ts = datetime.now(UTC) - timedelta(hours=48)
    (tmp_path / "last_backup_status.json").write_text(
        json.dumps(
            {
                "timestamp": stale_ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "ok": True,
                "detail": "ok",
                "artifacts": [],
            }
        )
    )

    response = await client.get("/health/detailed")
    body = response.json()["checks"]["backup"]
    # A backup that was fine when it ran, but ran too long ago, is not
    # "ok" from a monitoring standpoint — `ok` folds staleness in.
    assert body["ok"] is False
    assert body["stale"] is True


@pytest.mark.asyncio
async def test_detailed_health_reports_a_failed_backup(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("app.cli.db.backup_out_dir", lambda _: tmp_path)
    (tmp_path / "last_backup_status.json").write_text(
        json.dumps(
            {
                "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "ok": False,
                "detail": "pg_dump failed: connection refused",
                "artifacts": [],
            }
        )
    )

    response = await client.get("/health/detailed")
    body = response.json()["checks"]["backup"]
    assert body["ok"] is False
    assert "pg_dump failed" in body["detail"]


@pytest.mark.asyncio
async def test_detailed_health_survives_a_corrupt_status_file(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("app.cli.db.backup_out_dir", lambda _: tmp_path)
    (tmp_path / "last_backup_status.json").write_text("{not json")

    response = await client.get("/health/detailed")
    assert response.status_code == 200
    body = response.json()["checks"]["backup"]
    assert body["ok"] is False
    assert "unreadable" in body["detail"]
