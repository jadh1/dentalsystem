"""Tests for the ``dentisflow db backup`` CLI command.

The pg_dump/storage helpers are pure filesystem + subprocess calls, so
they run without a database: ``pg_dump`` is faked via monkeypatched
``shutil.which`` / ``subprocess.run``, storage roots are ``tmp_path``.
"""

from __future__ import annotations

import argparse
import io
import json
import subprocess
import tarfile
from pathlib import Path

from app.cli import db as db_cli


def _args(**overrides):
    base = {"out_dir": None, "keep": 7, "skip_storage": False, "age_recipient": None}
    base.update(overrides)
    return argparse.Namespace(**base)


def test_prune_backups_keeps_newest(tmp_path: Path) -> None:
    for name in (
        "full_20240101T000000Z.dump",
        "full_20240102T000000Z.dump",
        "full_20240103T000000Z.dump",
        "storage_20240101T000000Z.tar.gz",
    ):
        (tmp_path / name).write_bytes(b"x")
    pruned = db_cli.prune_backups(tmp_path, "full_", 2)
    assert [p.name for p in pruned] == ["full_20240101T000000Z.dump"]
    remaining = sorted(p.name for p in tmp_path.iterdir())
    assert remaining == [
        "full_20240102T000000Z.dump",
        "full_20240103T000000Z.dump",
        "storage_20240101T000000Z.tar.gz",
    ]


def test_prune_backups_floors_keep_and_protects_fresh_files(tmp_path: Path) -> None:
    oldest = tmp_path / "full_20240101T000000Z.dump"
    oldest.write_bytes(b"x")
    (tmp_path / "full_20240102T000000Z.dump").write_bytes(b"x")
    (tmp_path / "full_20240103T000000Z.dump").write_bytes(b"x")
    # keep=0 floors to 1; the protected oldest file survives pruning.
    pruned = db_cli.prune_backups(tmp_path, "full_", 0, protect={oldest})
    assert [p.name for p in pruned] == ["full_20240102T000000Z.dump"]
    assert oldest.exists()


def test_dump_database_missing_binary(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _: None)
    error = db_cli.dump_database("postgresql://x", tmp_path / "full.dump")
    assert error is not None and "pg_dump not found" in error
    assert not (tmp_path / "full.dump").exists()


def test_dump_database_failure(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/pg_dump")
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **k: subprocess.CompletedProcess(a[0], 1, b"", b"boom"),
    )
    target = tmp_path / "full.dump"
    error = db_cli.dump_database("postgresql://x", target)
    assert error is not None and "boom" in error
    assert not target.exists()


def test_dump_database_timeout(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/pg_dump")

    def _hang(*a, **k):
        raise subprocess.TimeoutExpired(cmd=a[0], timeout=3600)

    monkeypatch.setattr("subprocess.run", _hang)
    target = tmp_path / "full.dump"
    error = db_cli.dump_database("postgresql://x", target)
    assert error is not None and "timed out" in error
    assert not target.exists()


def test_snapshot_storage_skips_backups_dir(tmp_path: Path) -> None:
    (tmp_path / "documents").mkdir()
    (tmp_path / "documents" / "a.bin").write_bytes(b"data")
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "old.dump").write_bytes(b"old")
    target = tmp_path / "out" / "storage.tar.gz"
    target.parent.mkdir()
    db_cli.snapshot_storage(tmp_path, target, tmp_path / "out")
    names = tarfile.open(target).getnames()
    assert "documents" in names
    assert not any(n.startswith("backups") for n in names)


def test_snapshot_storage_skips_out_dir_inside_root(tmp_path: Path) -> None:
    (tmp_path / "documents").mkdir()
    out_dir = tmp_path / "nightly"
    out_dir.mkdir()
    (out_dir / "full_x.dump").write_bytes(b"x")
    target = out_dir / "storage.tar.gz"
    db_cli.snapshot_storage(tmp_path, target, out_dir)
    names = tarfile.open(target).getnames()
    assert "documents" in names
    assert "nightly" not in names


def test_snapshot_storage_skips_nested_out_dir(tmp_path: Path) -> None:
    (tmp_path / "documents").mkdir()
    nested = tmp_path / "x" / "y"
    nested.mkdir(parents=True)
    (nested / "full_x.dump").write_bytes(b"x")
    target = nested / "storage.tar.gz"
    db_cli.snapshot_storage(tmp_path, target, nested)
    names = tarfile.open(target).getnames()
    assert "documents" in names
    assert "x" not in names


def test_snapshot_storage_skips_target_in_storage_root(tmp_path: Path) -> None:
    (tmp_path / "documents").mkdir()
    (tmp_path / "documents" / "a.bin").write_bytes(b"data")
    target = tmp_path / "storage_20240101T000000Z.tar.gz"
    assert db_cli.snapshot_storage(tmp_path, target, tmp_path) is None
    names = tarfile.open(target).getnames()
    assert "documents" in names
    assert target.name not in names


def test_snapshot_storage_open_failure(monkeypatch, tmp_path: Path) -> None:
    def _boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr("tarfile.open", _boom)
    target = tmp_path / "storage.tar.gz"
    error = db_cli.snapshot_storage(tmp_path, target, tmp_path)
    assert error is not None and "disk full" in error
    assert not target.exists()


def test_snapshot_storage_add_failure_removes_partial(monkeypatch, tmp_path: Path) -> None:
    (tmp_path / "documents").mkdir()
    (tmp_path / "documents" / "a.bin").write_bytes(b"data")

    def _boom(self, *a, **k):
        raise OSError("vanished mid-run")

    monkeypatch.setattr("tarfile.TarFile.add", _boom)
    target = tmp_path / "storage.tar.gz"
    error = db_cli.snapshot_storage(tmp_path, target, tmp_path)
    assert error is not None and "vanished mid-run" in error
    assert not target.exists()


def test_cmd_backup_storage_failure_exits_four(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/pg_dump")

    def _ok(*a, **k):
        k["stdout"].write(b"DUMP")
        return subprocess.CompletedProcess(a[0], 0, b"", b"")

    monkeypatch.setattr("subprocess.run", _ok)
    monkeypatch.setattr("tarfile.open", lambda *a, **k: (_ for _ in ()).throw(OSError("no space")))
    storage = tmp_path / "storage"
    (storage / "documents").mkdir(parents=True)
    monkeypatch.setattr("app.cli.db.settings", _Settings(storage, tmp_path / "backups"))
    code = db_cli._cmd_backup(_args())
    assert code == 4
    assert "no space" in capsys.readouterr().out
    assert list((storage / "backups").glob("storage_*.tar.gz")) == []


def test_cmd_backup_skip_storage_still_prunes_storage(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/pg_dump")

    def _ok(*a, **k):
        k["stdout"].write(b"DUMP")
        return subprocess.CompletedProcess(a[0], 0, b"", b"")

    monkeypatch.setattr("subprocess.run", _ok)
    for name in (
        "storage_20240101T000000Z.tar.gz",
        "storage_20240102T000000Z.tar.gz",
        "storage_20240103T000000Z.tar.gz",
    ):
        (tmp_path / name).write_bytes(b"old")
    monkeypatch.setattr("app.cli.db.settings", _Settings(tmp_path, tmp_path))
    code = db_cli._cmd_backup(_args(out_dir=str(tmp_path), keep=2, skip_storage=True))
    assert code == 0
    remaining = sorted(p.name for p in tmp_path.glob("storage_*.tar.gz"))
    assert remaining == [
        "storage_20240102T000000Z.tar.gz",
        "storage_20240103T000000Z.tar.gz",
    ]


def test_dsn_and_env_splits_encoded_password() -> None:
    clean, env = db_cli._dsn_and_env("postgresql://dental:p%40ss%3Aw0rd@db:5432/dental_clinic")
    assert env["PGPASSWORD"] == "p@ss:w0rd"
    assert "p%40ss" not in clean and "@db:5432" in clean


def test_dsn_and_env_without_password(monkeypatch) -> None:
    monkeypatch.delenv("PGPASSWORD", raising=False)
    clean, env = db_cli._dsn_and_env("postgresql://dental@db:5432/dental_clinic")
    assert clean == "postgresql://dental@db:5432/dental_clinic"
    assert "PGPASSWORD" not in env


def test_cmd_backup_rejects_keep_zero(tmp_path: Path) -> None:
    code = db_cli._cmd_backup(_args(out_dir=str(tmp_path), keep=0))
    assert code == 2


def test_cmd_backup_missing_pg_dump(monkeypatch, tmp_path: Path, capsys) -> None:
    monkeypatch.setattr("shutil.which", lambda _: None)
    code = db_cli._cmd_backup(_args(out_dir=str(tmp_path)))
    assert code == 3
    assert "pg_dump not found" in capsys.readouterr().out


class _FakeS3Client:
    """Mimics the two boto3 calls snapshot_s3_storage makes."""

    def __init__(self, objects: dict[str, bytes]):
        self._objects = objects

    def get_paginator(self, _name):
        return self

    def paginate(self, **_kw):
        from datetime import UTC, datetime

        yield {
            "Contents": [{"Key": key, "LastModified": datetime.now(UTC)} for key in self._objects]
        }

    def get_object(self, Bucket, Key):  # noqa: N803 - mirrors boto3's own param casing
        return {"Body": io.BytesIO(self._objects[Key])}


def _patch_boto3_session(monkeypatch, objects: dict[str, bytes]):
    import boto3

    client = _FakeS3Client(objects)
    monkeypatch.setattr(
        boto3, "Session", lambda **_kw: type("S", (), {"client": lambda self, *a, **k: client})()
    )


def test_cmd_backup_s3_mode_actually_backs_up_the_bucket(
    monkeypatch, tmp_path: Path, capsys
) -> None:
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/pg_dump")

    def _ok(*a, **k):
        k["stdout"].write(b"DUMP")
        return subprocess.CompletedProcess(a[0], 0, b"", b"")

    monkeypatch.setattr("subprocess.run", _ok)
    _patch_boto3_session(monkeypatch, {"patients/1/xray.jpg": b"xray-bytes"})
    storage = tmp_path / "storage"
    (storage / "documents").mkdir(parents=True)
    (storage / "documents" / "a.bin").write_bytes(b"data")
    monkeypatch.setattr("app.cli.db.settings", _S3Settings(storage))
    code = db_cli._cmd_backup(_args())
    assert code == 0
    out = capsys.readouterr().out
    assert "s3 media ->" in out
    dest = storage / "backups"
    # The bucket is now actually archived (SB-5) — not just warned about.
    s3_tars = sorted(dest.glob("s3_*.tar.gz"))
    assert len(s3_tars) == 1
    assert tarfile.open(s3_tars[0]).getnames() == ["patients/1/xray.jpg"]
    assert (s3_tars[0].with_name(s3_tars[0].name + ".sha256")).exists()
    # documents/ and migration-import/ on the local volume are still
    # covered too, even in S3 mode.
    assert len(list(dest.glob("storage_*.tar.gz"))) == 1


def test_cmd_backup_s3_mode_still_tars_with_skip_storage(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/pg_dump")

    def _ok(*a, **k):
        k["stdout"].write(b"DUMP")
        return subprocess.CompletedProcess(a[0], 0, b"", b"")

    monkeypatch.setattr("subprocess.run", _ok)
    _patch_boto3_session(monkeypatch, {})
    storage = tmp_path / "storage"
    (storage / "documents").mkdir(parents=True)
    monkeypatch.setattr("app.cli.db.settings", _S3Settings(storage))
    code = db_cli._cmd_backup(_args(out_dir=str(storage / "backups"), skip_storage=True))
    assert code == 0
    assert list((storage / "backups").glob("storage_*.tar.gz")) == []
    assert len(list((storage / "backups").glob("s3_*.tar.gz"))) == 1


def test_cmd_backup_s3_failure_exits_five(monkeypatch, tmp_path: Path, capsys) -> None:
    """GitHub #42 (DF-41, B13-T): the name promised exit code 5, but the
    body only asserted that an unhandled RuntimeError propagated — the
    operational error-reporting contract (clean exit code, a failure
    marker a monitor can read, no incomplete S3 artifact left behind,
    the already-completed DB dump preserved) was never actually
    checked. The injected failure is also now a real botocore
    exception (``NoCredentialsError``), the realistic shape of an
    S3-client construction failure, not an arbitrary ``RuntimeError``.
    """
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/pg_dump")

    def _ok(*a, **k):
        k["stdout"].write(b"DUMP")
        return subprocess.CompletedProcess(a[0], 0, b"", b"")

    monkeypatch.setattr("subprocess.run", _ok)

    import boto3
    from botocore.exceptions import NoCredentialsError

    class _BrokenSession:
        def client(self, *_a, **_k):
            raise NoCredentialsError()

    monkeypatch.setattr(boto3, "Session", lambda **_kw: _BrokenSession())
    storage = tmp_path / "storage"
    (storage / "documents").mkdir(parents=True)
    monkeypatch.setattr("app.cli.db.settings", _S3Settings(storage))

    code = db_cli._cmd_backup(_args())

    assert code == 5
    backups = storage / "backups"
    # The DB dump completed before the S3 step ran — it and its checksum
    # must survive a later S3 failure, not be rolled back.
    dumps = list(backups.glob("full_*.dump"))
    assert len(dumps) == 1
    assert dumps[0].with_name(dumps[0].name + ".sha256").exists()
    # The S3 step never got far enough to write a tarball at all — no
    # partial/incomplete artifact left on disk.
    assert list(backups.glob("s3_*.tar.gz")) == []
    status = json.loads((backups / "last_backup_status.json").read_text())
    assert status["ok"] is False
    assert "credentials" in status["detail"].lower()
    assert status["artifacts"] == [dumps[0].name]


def test_cmd_backup_local_mode_writes_no_s3_tarball(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/pg_dump")

    def _ok(*a, **k):
        k["stdout"].write(b"DUMP")
        return subprocess.CompletedProcess(a[0], 0, b"", b"")

    monkeypatch.setattr("subprocess.run", _ok)
    storage = tmp_path / "storage"
    (storage / "documents").mkdir(parents=True)
    monkeypatch.setattr("app.cli.db.settings", _Settings(storage, tmp_path / "backups"))
    code = db_cli._cmd_backup(_args())
    assert code == 0
    assert list((storage / "backups").glob("s3_*.tar.gz")) == []


def test_cmd_backup_success(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/pg_dump")

    def _ok(*a, **k):
        k["stdout"].write(b"DUMP")
        return subprocess.CompletedProcess(a[0], 0, b"", b"")

    monkeypatch.setattr("subprocess.run", _ok)
    storage = tmp_path / "storage"
    (storage / "documents").mkdir(parents=True)
    (storage / "documents" / "a.bin").write_bytes(b"data")
    (storage / "backups").mkdir()
    monkeypatch.setattr("app.cli.db.settings", _Settings(storage, tmp_path / "backups"))
    code = db_cli._cmd_backup(_args())
    assert code == 0
    dest = storage / "backups"
    dumps = sorted(dest.glob("full_*.dump"))
    tars = sorted(dest.glob("storage_*.tar.gz"))
    assert len(dumps) == 1 and dumps[0].read_bytes() == b"DUMP"
    assert len(tars) == 1
    # Every artifact gets a verifiable checksum (SB-5).
    assert db_cli.verify_checksum(dumps[0])
    assert db_cli.verify_checksum(tars[0])
    # And a durable, queryable last-run result for monitoring/alerting.
    status = json.loads((dest / "last_backup_status.json").read_text())
    assert status["ok"] is True
    assert dumps[0].name in status["artifacts"]
    assert tars[0].name in status["artifacts"]


def test_cmd_backup_failure_writes_status_file(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _: None)
    code = db_cli._cmd_backup(_args(out_dir=str(tmp_path)))
    assert code == 3
    status = json.loads((tmp_path / "last_backup_status.json").read_text())
    assert status["ok"] is False
    assert "pg_dump not found" in status["detail"]


def test_write_checksum_round_trips(tmp_path: Path) -> None:
    target = tmp_path / "artifact.bin"
    target.write_bytes(b"some backup bytes")
    sidecar = db_cli.write_checksum(target)
    assert sidecar.name == "artifact.bin.sha256"
    assert db_cli.verify_checksum(target) is True
    target.write_bytes(b"corrupted!")
    assert db_cli.verify_checksum(target) is False


def test_verify_checksum_missing_sidecar(tmp_path: Path) -> None:
    target = tmp_path / "artifact.bin"
    target.write_bytes(b"data")
    assert db_cli.verify_checksum(target) is False


def test_encrypt_backup_file_missing_binary(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _: None)
    target = tmp_path / "artifact.bin"
    target.write_bytes(b"data")
    error = db_cli.encrypt_backup_file(target, "age1recipient")
    assert error is not None and "age not found" in error
    assert target.exists()  # plaintext is never touched on failure


def test_encrypt_backup_file_keeps_plaintext_on_success(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("shutil.which", lambda _: "/usr/bin/age")

    def _ok(args, **k):
        Path(args[args.index("-o") + 1]).write_bytes(b"ENCRYPTED")
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr("subprocess.run", _ok)
    target = tmp_path / "artifact.bin"
    target.write_bytes(b"plaintext")
    error = db_cli.encrypt_backup_file(target, "age1recipient")
    assert error is None
    assert target.exists() and target.read_bytes() == b"plaintext"
    assert (tmp_path / "artifact.bin.age").read_bytes() == b"ENCRYPTED"


def test_cmd_backup_encrypts_when_recipient_configured(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/pg_dump" if name == "pg_dump" else "/usr/bin/age"
    )

    def _run(*a, **k):
        if a[0][0] == "age":
            Path(a[0][a[0].index("-o") + 1]).write_bytes(b"ENC")
            return subprocess.CompletedProcess(a[0], 0, b"", b"")
        k["stdout"].write(b"DUMP")
        return subprocess.CompletedProcess(a[0], 0, b"", b"")

    monkeypatch.setattr("subprocess.run", _run)
    storage = tmp_path / "storage"
    (storage / "documents").mkdir(parents=True)
    monkeypatch.setattr("app.cli.db.settings", _Settings(storage, tmp_path / "backups"))
    code = db_cli._cmd_backup(_args(out_dir=str(storage / "backups"), age_recipient="age1x"))
    assert code == 0
    dest = storage / "backups"
    assert len(list(dest.glob("full_*.dump.age"))) == 1
    assert len(list(dest.glob("full_*.dump"))) == 1  # plaintext kept alongside


def test_prune_backups_sweeps_sidecars_too(tmp_path: Path) -> None:
    for ts in ("20240101T000000Z", "20240102T000000Z", "20240103T000000Z"):
        base = tmp_path / f"full_{ts}.dump"
        base.write_bytes(b"x")
        (base.with_name(base.name + ".sha256")).write_text("checksum\n")
        (base.with_name(base.name + ".age")).write_bytes(b"enc")
    db_cli.prune_backups(tmp_path, "full_", 2)
    remaining = sorted(p.name for p in tmp_path.iterdir())
    assert remaining == [
        "full_20240102T000000Z.dump",
        "full_20240102T000000Z.dump.age",
        "full_20240102T000000Z.dump.sha256",
        "full_20240103T000000Z.dump",
        "full_20240103T000000Z.dump.age",
        "full_20240103T000000Z.dump.sha256",
    ]


class _Settings:
    STORAGE_BACKEND = "local"
    STORAGE_S3_BUCKET = ""
    STORAGE_S3_REGION = ""
    STORAGE_S3_ENDPOINT_URL = ""
    STORAGE_S3_ACCESS_KEY_ID = ""
    STORAGE_S3_SECRET_ACCESS_KEY = ""
    BACKUP_AGE_RECIPIENT = ""

    def __init__(self, storage: Path, _out: Path):
        self.STORAGE_LOCAL_PATH = str(storage)
        self.DATABASE_URL = "postgresql://x"


class _S3Settings(_Settings):
    def __init__(self, storage: Path, bucket: str = "dentisflow-media-test"):
        super().__init__(storage, storage / "backups")
        self.STORAGE_BACKEND = "s3"
        self.STORAGE_S3_BUCKET = bucket


def test_backup_parser_wires_command() -> None:
    from app.cli.__main__ import build_parser

    args = build_parser().parse_args(["db", "backup", "--keep", "3", "--skip-storage"])
    assert args.db_command == "backup"
    assert args.keep == 3
    assert args.skip_storage is True
    assert callable(args.func)
