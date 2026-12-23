"""``dentisflow db ...`` subcommands.

``db upgrade`` is what the container entrypoint runs before uvicorn
instead of ``alembic upgrade heads`` (ADR 0020): it applies the core
heads plus the branch head of every module that is ``installed`` — or,
when ``core_module`` has no row for it yet, whose manifest says
``auto_install``. A branch nobody installed is never applied, so an
uninstalled module's tables do not come back on the next restart
(issue #91). Installing a module applies its branch through the pending
processor, as before.

Runs Alembic in-process: there is no event loop in the CLI, so
``env.py``'s ``asyncio.run`` is fine here (the lifespan can't do that,
hence the processor's subprocess).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import shutil
import subprocess
import tarfile
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import text

from app.config import settings
from app.core.plugins.alembic_paths import alembic_cfg_path, boot_upgrade_targets
from app.core.plugins.loader import register_discovered
from app.core.plugins.state import ModuleState
from app.database import async_session_maker


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser("db", help="Database schema operations")
    db_sub = parser.add_subparsers(dest="db_command", required=True)

    p_upgrade = db_sub.add_parser(
        "upgrade",
        help="Apply core migrations plus the branches of installed modules (boot step)",
    )
    p_upgrade.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the Alembic targets without applying them",
    )
    p_upgrade.set_defaults(func=_cmd_upgrade)

    p_backup = db_sub.add_parser(
        "backup",
        help="Full-database pg_dump plus storage snapshot for disaster recovery",
    )
    p_backup.add_argument(
        "--out-dir",
        default=None,
        help="Backup directory (default: <storage>/backups)",
    )
    p_backup.add_argument(
        "--keep",
        type=int,
        default=7,
        help="Retain the newest N backups per kind (default: 7)",
    )
    p_backup.add_argument(
        "--skip-storage",
        action="store_true",
        help="Skip the storage tarball (database dump only)",
    )
    p_backup.add_argument(
        "--age-recipient",
        default=None,
        help=(
            "age public key (age1...) to also write an encrypted .age copy of each "
            "artifact, for off-host storage. Defaults to BACKUP_AGE_RECIPIENT. The "
            "plaintext artifact is kept too, for fast same-host restores (#B13-DR)."
        ),
    )
    p_backup.set_defaults(func=_cmd_backup)

    p_drift = db_sub.add_parser(
        "check-drift",
        help=(
            "Compare the live schema DATABASE_URL points at against the ORM models — "
            "catches a persistent database whose alembic_version is stamped behind "
            "(or disagrees with) what its own columns/tables actually are"
        ),
    )
    p_drift.set_defaults(func=_cmd_check_drift)


def _cmd_upgrade(args: argparse.Namespace) -> int:
    modules = register_discovered()
    states = asyncio.run(_load_states())

    def wanted(module) -> bool:
        state = states.get(module.name)
        if state is None:
            return module.get_manifest().auto_install
        return state == ModuleState.INSTALLED.value

    targets = boot_upgrade_targets(modules, wanted)
    if not targets:
        print("db upgrade: no Alembic targets (no script directory?)")
        return 1

    print(f"db upgrade: targets = {targets}")
    if args.dry_run:
        return 0

    from alembic.config import Config

    from alembic import command

    cfg = Config(str(alembic_cfg_path()))
    for target in targets:
        command.upgrade(cfg, target)
    print(f"db upgrade: applied {len(targets)} target(s)")
    return 0


def _cmd_check_drift(args: argparse.Namespace) -> int:
    """Exit 0 if the live schema at DATABASE_URL matches the models,
    non-zero (with the real diff printed) otherwise.

    Deliberately reuses app.core.utils.schema_drift — the exact same
    comparison tests/test_alembic_model_parity.py runs against a fresh
    scratch database — so this and that test can never silently diverge
    on what counts as drift. The difference is only which database:
    that test always starts empty; this command runs against whatever
    persistent database is actually configured, which is the only way
    to catch the class of drift found during the CI repair #203/#204/
    #384 database-migration-integrity investigation (notifications'
    notif_0024: a migration's DDL had been applied to the shared dev
    database without its own alembic_version stamp ever committing, so
    every later upgrade attempt failed with a cryptic
    DuplicateColumnError instead of a clear diagnosis).
    """
    return asyncio.run(_check_drift_async())


async def _check_drift_async() -> int:
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.core.utils.schema_drift import app_tables, column_level_drift, compare_live_connection

    # register_discovered() (same call _cmd_upgrade already makes) is what
    # actually maps every module's models onto Base.registry in a bare CLI
    # process — a plain `importlib.import_module(".models")` loop alone
    # leaves most modules unmapped here (confirmed directly: without this,
    # compare_metadata reported ~20 real, legitimate tables as "remove_table"
    # simply because nothing had registered them yet). The test-suite
    # equivalent of this check never needed it explicitly because
    # conftest.py's own session-wide imports + register_discovered() call
    # already ran before any test function executes.
    register_discovered()

    engine = create_async_engine(settings.DATABASE_URL)
    try:
        async with engine.connect() as conn:
            diffs = await compare_live_connection(conn)
    finally:
        await engine.dispose()

    owned_tables = app_tables()
    drift = column_level_drift(diffs, owned_tables)
    if not drift:
        print("db check-drift: schema matches the models, no drift found")
        return 0

    print("db check-drift: the live schema disagrees with the models:")
    for entry in drift:
        print(f"  entry: {entry}")
    print()
    print(
        "If this is a column/table a migration genuinely never created, add the "
        "missing migration. If the column already exists physically but "
        "alembic_version is stamped behind the revision that creates it (verify the "
        "shape matches that migration's own op.add_column/create_table exactly before "
        "trusting this), the safe repair is `alembic stamp <that revision>` followed "
        "by a normal `db upgrade` — never a blind stamp to heads, and never on a "
        "production database without the same column-by-column verification done here."
    )
    return 1


async def _load_states() -> dict[str, str]:
    """``name -> state`` from ``core_module``, or ``{}`` before the table exists."""
    async with async_session_maker() as session:
        exists = await session.scalar(text("SELECT to_regclass('core_module')"))
        if exists is None:
            return {}
        rows = await session.execute(text("SELECT name, state FROM core_module"))
        return {name: state for name, state in rows.all()}


def backup_out_dir(out_dir: str | None) -> Path:
    """Resolve the backup directory (explicit arg wins, else the storage volume)."""
    return Path(out_dir) if out_dir else Path(settings.STORAGE_LOCAL_PATH) / "backups"


def prune_backups(
    out_dir: Path, prefix: str, keep: int, protect: set[Path] = frozenset()
) -> list[Path]:
    """Delete all but the newest ``keep`` files starting with ``prefix``.

    ``keep`` is floored at 1 and files in ``protect`` (just written by
    this run) are never pruned. Returns the pruned paths.
    Lexicographic order == chronological order because every backup
    filename embeds a ``%Y%m%dT%H%M%SZ`` timestamp.
    """
    keep = max(keep, 1)
    # Only primary artifacts count against `keep` — a `.sha256`/`.age`
    # sidecar is never on its own in this glob (it never starts with
    # the bare prefix without its primary file's full name first), so
    # it can't dilute the budget; it's swept below once its primary is.
    candidates = sorted(
        p for p in out_dir.glob(f"{prefix}*") if p.suffix not in {".sha256", ".age"}
    )
    pruned = [p for p in candidates[: max(0, len(candidates) - keep)] if p not in protect]
    for path in pruned:
        path.unlink()
        for sidecar_suffix in (".sha256", ".age"):
            sidecar = path.with_name(path.name + sidecar_suffix)
            sidecar.unlink(missing_ok=True)
    return pruned


def _dsn_and_env(dsn: str) -> tuple[str, dict]:
    """Split the password out of the DSN into ``PGPASSWORD`` so the
    secret never appears in the process list (``ps``)."""
    import os
    from urllib.parse import unquote, urlparse, urlunparse

    parts = urlparse(dsn)
    env = dict(os.environ)
    password = parts.password or ""
    if password:
        # urlparse yields the percent-encoded form; libpq decodes.
        env["PGPASSWORD"] = unquote(password)
        netloc = parts.hostname or ""
        if parts.port:
            netloc += f":{parts.port}"
        if parts.username:
            netloc = f"{parts.username}@{netloc}"
        dsn = urlunparse(parts._replace(netloc=netloc))
    return dsn, env


def dump_database(dsn: str, target: Path) -> str | None:
    """Stream ``pg_dump --format=custom`` into ``target``. None on success,
    else a human-readable error (missing binary, failure, empty output).

    Streams to disk (never buffers the dump in memory) and passes the
    password via ``PGPASSWORD``, never the command line. A failed run
    never leaves a partial file behind.
    """
    if shutil.which("pg_dump") is None:
        return "pg_dump not found on PATH; cannot back up the database"
    clean_dsn, env = _dsn_and_env(dsn)
    try:
        with target.open("wb") as handle:
            proc = subprocess.run(
                ["pg_dump", "--format=custom", "--no-owner", clean_dsn],
                stdout=handle,
                stderr=subprocess.PIPE,
                timeout=3600,
                env=env,
            )
    except subprocess.TimeoutExpired:
        target.unlink(missing_ok=True)
        return "pg_dump timed out after 3600 seconds"
    if proc.returncode != 0:
        target.unlink(missing_ok=True)
        return f"pg_dump failed: {proc.stderr.decode(errors='replace').strip()}"
    if target.stat().st_size == 0:
        target.unlink(missing_ok=True)
        return "pg_dump produced an empty backup"
    return None


def snapshot_storage(storage_root: Path, target: Path, out_dir: Path) -> str | None:
    """Tarball the storage volume, excluding the backup destination
    itself (it may live inside the volume at any depth — archiving it
    would recurse) and the tarball being written (``--out-dir`` may be
    the storage root itself). None on success, else a human-readable
    error. Like :func:`dump_database`, a failed run never leaves a
    partial file behind."""
    out_resolved = out_dir.resolve()
    target_resolved = target.resolve()
    failed: tuple[str, OSError] | None = None
    try:
        with tarfile.open(target, "w:gz") as tar:
            for child in sorted(storage_root.iterdir()):
                if child.resolve() == target_resolved:
                    continue
                try:
                    # Skip the child that is (or contains) the backup
                    # destination at any depth.
                    out_resolved.relative_to(child.resolve())
                    continue
                except ValueError:
                    pass
                if child.name == "backups":
                    continue
                try:
                    tar.add(child, arcname=child.name)
                except OSError as exc:
                    # Unlink below, once the with-block has closed
                    # the handle (Windows locks open files).
                    failed = (child.name, exc)
                    break
    except OSError as exc:
        target.unlink(missing_ok=True)
        return f"storage snapshot failed: {exc}"
    if failed is not None:
        target.unlink(missing_ok=True)
        return f"storage snapshot failed on {failed[0]}: {failed[1]}"
    return None


def write_checksum(target: Path) -> Path:
    """SHA-256 of ``target``, written to ``<target>.sha256`` in the
    standard ``sha256sum``-compatible ``<digest>  <filename>`` form
    (so ``sha256sum -c`` works directly against it during a restore —
    integrity verification, not just a side-effect)."""
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    sidecar = target.with_name(target.name + ".sha256")
    sidecar.write_text(f"{digest.hexdigest()}  {target.name}\n")
    return sidecar


def verify_checksum(target: Path) -> bool:
    """Recompute ``target``'s SHA-256 and compare against its
    ``.sha256`` sidecar. Used by the DR drill (SD-4) and restore docs —
    a backup that cannot verify its own checksum is not a backup."""
    sidecar = target.with_name(target.name + ".sha256")
    if not sidecar.exists():
        return False
    recorded = sidecar.read_text().split()[0]
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == recorded


def encrypt_backup_file(target: Path, recipient: str) -> str | None:
    """Write ``<target>.age`` alongside the plaintext (never replacing
    it — same-host restores stay fast and don't need the private key;
    see docs/workflows/backup-restore.md §2 for the off-host-copy
    rationale). None on success, else a human-readable error. Mirrors
    :func:`dump_database`'s "never leave a partial file" contract."""
    if shutil.which("age") is None:
        return "age not found on PATH; cannot encrypt (artifact is still written, plaintext)"
    encrypted = target.with_name(target.name + ".age")
    proc = subprocess.run(
        ["age", "-r", recipient, "-o", str(encrypted), str(target)],
        capture_output=True,
        timeout=3600,
    )
    if proc.returncode != 0:
        encrypted.unlink(missing_ok=True)
        return f"age encryption failed: {proc.stderr.decode(errors='replace').strip()}"
    return None


def snapshot_s3_storage(
    bucket: str,
    region: str,
    endpoint_url: str,
    access_key_id: str,
    secret_access_key: str,
    target: Path,
) -> str | None:
    """Tarball every object in the S3(-compatible) media bucket into
    ``target``. This is the actual backup ``db backup`` only *warned*
    about missing before (SB-5) — relying solely on "enable versioning
    on the bucket, provider-side" is a runbook suggestion an operator
    may never act on, not a backup this tool can verify. Portable
    across providers (plain GET per object), so it needs no
    provider-specific replication/versioning feature to be enabled.

    Each object is streamed straight from the S3 response body into the
    tar entry (GitHub #41, DF-40 · B13-B) — never buffered whole in
    memory first. ``info.size`` comes from the listing's own ``Size``
    field (already known from ``list_objects_v2``, no extra API call),
    and ``tarfile.addfile`` copies the body in small fixed-size chunks
    regardless of the object's real size, so memory use does not scale
    with the largest object in the bucket. The body is always closed,
    success or failure.

    None on success, else a human-readable error; never leaves a
    partial file behind, same contract as :func:`snapshot_storage`."""
    try:
        import boto3
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        return "boto3 not installed; cannot back up S3 storage"

    # GitHub #42 (DF-41, B13-T): session/client construction used to sit
    # outside this try block, so a BotoCoreError there (e.g.
    # NoCredentialsError, NoRegionError) propagated uncaught instead of
    # degrading to a clean error string — exactly the "initialization
    # error" half of this function's own "never raises" contract.
    try:
        session = boto3.Session(
            region_name=region or None,
            aws_access_key_id=access_key_id or None,
            aws_secret_access_key=secret_access_key or None,
        )
        client_kwargs: dict[str, object] = {}
        if endpoint_url:
            client_kwargs["endpoint_url"] = endpoint_url
        client = session.client("s3", **client_kwargs)

        with tarfile.open(target, "w:gz") as tar:
            paginator = client.get_paginator("list_objects_v2")
            object_count = 0
            for page in paginator.paginate(Bucket=bucket):
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    body = client.get_object(Bucket=bucket, Key=key)["Body"]
                    try:
                        info = tarfile.TarInfo(name=key)
                        info.size = obj["Size"]
                        info.mtime = int(obj["LastModified"].timestamp())
                        tar.addfile(info, fileobj=body)
                    finally:
                        body.close()
                    object_count += 1
    except (ClientError, BotoCoreError) as exc:
        target.unlink(missing_ok=True)
        return f"S3 storage snapshot failed: {exc}"
    except OSError as exc:
        target.unlink(missing_ok=True)
        return f"S3 storage snapshot failed: {exc}"
    if object_count == 0:
        # An empty bucket is plausible (a brand-new clinic) — not an
        # error, but worth being loud about so a silent misconfiguration
        # (wrong bucket name, wrong credentials scoping to nothing)
        # doesn't masquerade as "backed up fine" forever.
        print(f"db backup: WARNING — S3 bucket '{bucket}' snapshot contains 0 objects", flush=True)
    return None


def write_backup_status(out_dir: Path, ok: bool, detail: str, artifacts: list[str]) -> None:
    """Durable, queryable last-run result (SB-5's "failure detection and
    operational alerts" — a human/monitor reads this, and `GET
    /health/detailed` (SB-1, `app/main.py`) does too). Deliberately a
    plain file, not a DB row: a backup that depends on the database
    it's backing up being reachable to report its own status is a bad
    design."""
    status_path = out_dir / "last_backup_status.json"
    status_path.write_text(
        json.dumps(
            {
                "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "ok": ok,
                "detail": detail,
                "artifacts": artifacts,
            },
            indent=2,
        )
        + "\n"
    )


def _finalize_artifact(path: Path, age_recipient: str | None) -> None:
    """Checksum, then (optionally) encrypt — every artifact goes
    through the same two steps, so no backup kind can accidentally
    skip integrity verification or off-host encryption support."""
    write_checksum(path)
    print(f"db backup: checksum -> {path.name}.sha256")
    if age_recipient:
        error = encrypt_backup_file(path, age_recipient)
        if error is not None:
            print(f"db backup: {error}", flush=True)
        else:
            print(f"db backup: encrypted -> {path.name}.age")


def _cmd_backup(args: argparse.Namespace) -> int:
    from app.core.plugins.processor import _pg_dump_dsn

    if args.keep < 1:
        print("db backup: --keep must be >= 1", flush=True)
        return 2
    out_dir = backup_out_dir(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    age_recipient = args.age_recipient or settings.BACKUP_AGE_RECIPIENT or None

    db_target = out_dir / f"full_{timestamp}.dump"
    error = dump_database(_pg_dump_dsn(settings.DATABASE_URL), db_target)
    if error is not None:
        print(f"db backup: {error}", flush=True)
        write_backup_status(out_dir, ok=False, detail=error, artifacts=[])
        return 3
    print(f"db backup: database -> {db_target}")
    written = {db_target}
    artifacts = [db_target.name]
    _finalize_artifact(db_target, age_recipient)

    if settings.STORAGE_BACKEND == "s3":
        s3_target = out_dir / f"s3_{timestamp}.tar.gz"
        error = snapshot_s3_storage(
            settings.STORAGE_S3_BUCKET,
            settings.STORAGE_S3_REGION,
            settings.STORAGE_S3_ENDPOINT_URL,
            settings.STORAGE_S3_ACCESS_KEY_ID,
            settings.STORAGE_S3_SECRET_ACCESS_KEY,
            s3_target,
        )
        if error is not None:
            print(f"db backup: {error}", flush=True)
            write_backup_status(out_dir, ok=False, detail=error, artifacts=artifacts)
            return 5
        print(f"db backup: s3 media -> {s3_target}")
        written.add(s3_target)
        artifacts.append(s3_target.name)
        _finalize_artifact(s3_target, age_recipient)
        # The local volume still holds documents/ and migration-import/
        # even in S3 mode (media/CLAUDE.md) — the tarball below still
        # covers those, same as local-backend mode.

    if not args.skip_storage:
        storage_target = out_dir / f"storage_{timestamp}.tar.gz"
        error = snapshot_storage(Path(settings.STORAGE_LOCAL_PATH), storage_target, out_dir)
        if error is not None:
            print(f"db backup: {error}", flush=True)
            write_backup_status(out_dir, ok=False, detail=error, artifacts=artifacts)
            return 4
        print(f"db backup: storage -> {storage_target}")
        written.add(storage_target)
        artifacts.append(storage_target.name)
        _finalize_artifact(storage_target, age_recipient)
    # Prune every kind even when --skip-storage/local-only: without this
    # a cron that only ever hits one branch keeps every old artifact of
    # the others forever. Harmless to call for a kind with zero files.
    pruned = prune_backups(out_dir, "storage_", args.keep, protect=written)
    pruned += prune_backups(out_dir, "full_", args.keep, protect=written)
    pruned += prune_backups(out_dir, "s3_", args.keep, protect=written)
    for path in pruned:
        print(f"db backup: pruned {path.name}")

    write_backup_status(out_dir, ok=True, detail="ok", artifacts=artifacts)
    return 0
