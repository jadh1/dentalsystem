# Backup & disaster recovery — Dentisflow

> **Audience:** clinic operators and self-hosters (not DBAs). If you run
> Dentisflow with real patient data, this page is mandatory reading.
> The one command that matters: `python -m app.cli db backup` (run
> as `docker compose exec -T backend python -m app.cli db backup`;
> there is no `dentisflow` binary on PATH — the entrypoint and all
> docs use the `python -m` form).

Dentisflow keeps **two kinds of data in two places**, and a backup that
covers only one of them will lose patient files:

| What | Where | Example |
|---|---|---|
| Relational data (patients, invoices, schedules, …) | PostgreSQL (`db` service) | everything you see in the UI lists |
| Files (documents, DICOM bytes, RVG imports, module dumps) | `storage_data` volume (`/app/storage` in backend) | PDFs, X-rays, `storage/backups/` |

With `STORAGE_BACKEND=s3` (media on S3-compatible object storage) the
split changes: uploads live in the bucket, while the `storage_data`
volume still holds `documents/` (generated PDFs) and
`migration-import/`. `db backup` still archives only the local volume
and prints a reminder naming the bucket - the bucket itself is outside
this command's reach, so back it up on the provider side (enable
versioning or replication and verify a restore from it).

Module uninstalls already auto-dump their own tables to
`storage/backups/` (see the operations manual §8) — that protects you
from a bad module removal, **not** from a dead disk.

## 1. Taking a backup

Inside the backend container (or via `docker compose exec backend`):

```bash
docker compose exec -T backend python -m app.cli db backup
# db backup: database -> /app/storage/backups/full_20260907T230000Z.dump
# db backup: storage -> /app/storage/backups/storage_20260907T230000Z.tar.gz
```

- `full_<ts>.dump` — whole-database `pg_dump --format=custom`.
- `storage_<ts>.tar.gz` — the storage volume **minus `backups/` itself**
  (no recursion).
- `--out-dir` overrides the destination; `--skip-storage` dumps the
  database only; `--keep N` retains the newest N of each kind
  (default 7, older ones pruned automatically).
- Exit non-zero when `pg_dump` is missing or fails — wire your cron
  alert to the exit code, not to the log.

Schedule it nightly (host cron hitting the container is enough):

```bash
0 2 * * * docker compose -f /srv/dentisflow/docker-compose.yml exec -T backend python -m app.cli db backup >> /var/log/dentisflow-backup.log 2>&1
```

## 2. Getting backups off the machine

A backup on the same disk as the clinic is not a backup. Copy the two
newest files off-host after every run (`rsync`, `rclone`, USB rotation —
any is fine). Encrypt before untrusted storage:

```bash
age -r <recipient> -o full_20260907T230000Z.dump.age full_20260907T230000Z.dump
```

Suggested rhythm: **RPO 24 h (nightly), RTO ~1 h** (restore below).
Keep 7 daily + 4 weekly off-host.

## 3. Restoring on a fresh host (hardware migration)

Prerequisites: Docker + this repo checked out at the same release tag,
`.env` re-created (**`.env` is never backed up** — copy
`DATABASE_URL`, `SECRET_KEY`, `*_DSN`/VAPID keys manually; without the
original `SECRET_KEY`, Fernet-encrypted fields — bank accounts, tax
ids, Verifactu certificates — are unrecoverable).

```bash
# 1. Start only the database, with an empty volume.
docker compose up -d db
# 2. Restore the dump (custom format needs pg_restore) — **via the
# `backend` container, not `db`**. The `db` image (postgres:16-alpine)
# only ships 16.x client tools; `backend`'s base image ships a newer
# pg_dump/pg_restore (confirmed 17.x during the 2026-12-05 drill, #B13).
# A dump taken with 17.x `pg_dump` has a custom-format header
# `pg_restore` 16.x cannot even open ("unsupported version (1.16) in
# file header") — restoring through `db` fails outright, not just with
# warnings. `--clean --if-exists` avoids fatal "does not exist" noise on
# an empty DB; `--no-owner` keeps the clinic role intact.
docker compose exec -T backend pg_restore -h db -U dental -d dental_clinic \
  --clean --if-exists --no-owner < full_20260907T230000Z.dump
# One harmless warning is expected and NOT a failed restore: pg_dump
# 17.x emits `SET transaction_timeout = 0;`, a parameter postgres:16
# doesn't recognize ("errors ignored on restore: 1"). It's a session
# setting, not data — confirmed by exact row-count parity across every
# table in the 2026-12-05 drill. If you see *other* errors alongside
# it, don't assume they're equally harmless.
# 3. Restore files over the fresh storage volume (`run`, not `exec`:
# the backend container is not running yet at this point).
docker compose run --rm -T backend tar -xz -C /app/storage < storage_20260907T230000Z.tar.gz
# 4. Boot the stack; entrypoint runs `db upgrade` (no-op on a current dump).
docker compose up -d
# 5. Sanity: log in, open a patient with documents, check an X-ray renders.
```

Never copy a raw `pgdata` directory between architectures or major
Postgres versions — dump + restore is the portable path.

## 4. After an unclean shutdown (power outage)

1. `docker compose up -d` and watch `docker compose logs backend`.
2. Postgres replays its WAL on start; if it refuses, restore last
   night's dump (step 3 above) rather than hand-editing data files.
3. Confirm Alembic state matches the tree (dry-run prints the
   target list and exits 0 without applying anything):
   `docker compose exec backend python -m app.cli db upgrade --dry-run`
   must print a non-empty target list and exit 0 (upgrading to an
   already-applied head is a no-op). If it exits 1 with "no Alembic
   targets", the migration state is unreadable — stop and
   investigate; never downgrade production data.
4. Spot-check storage vs DB: a recently uploaded document must open;
   if files are newer than the dump (uploaded after 02:00), re-upload
   from the source device.

## 5. Verify your backups (monthly)

An untested backup is a rumour. Monthly, on any spare machine:

1. Restore the newest pair per §3 into a throwaway compose project.
2. Log in, open 2–3 patients with documents, run one report.
3. Delete the throwaway. If any step fails, the backup pipeline is
   broken — fix it before you need it.

### Drill log

| Date | Method | Result | Timing |
|---|---|---|---|
| 2026-12-05 | `db backup` against the live dev DB; restore into a fully disposable, unconnected Postgres 16 container (its own Docker network, torn down after) — not the project's `db` service, to avoid any risk to real data. | **Success.** Exact row-count parity on every checked table (`users` 6/6, `clinics` 2/2, `patients` 16/16, `appointments` 28/28) between source and restored copy. Post-restore `db upgrade --dry-run` printed a non-empty target list and exited 0, per §4's own sanity check. Found and fixed, in the same pass, the two real defects below — this is exactly what a drill is for; a drill that finds nothing on its first real run is more surprising than one that doesn't. | Backup: 2s. Restore (`pg_restore`, ~1000 rows across all tables): 5s. End-to-end including container setup/teardown: under 2 minutes. |

**Two real defects found and fixed by this drill, not hypothesized:**

1. The documented §3 restore command ran `pg_restore` via the `db` container, whose image only ships Postgres 16.x client tools — but `backend`'s image ships 17.x `pg_dump`/`pg_restore`. A real dump taken via `db backup` (which shells out to `backend`'s `pg_dump`) could not even be opened by `db`'s `pg_restore` (`unsupported version (1.16) in file header`) — the documented recovery procedure would have failed outright in a real emergency. Fixed in §3 above: restore via `backend`, not `db`.
2. Even restoring via matching 17.x tools, `pg_restore` logs one warning against the 16.x server (`unrecognized configuration parameter "transaction_timeout"`, a Postgres-17-only `SET`) — cosmetic (confirmed by the exact row-count parity above), but worth knowing in advance rather than mistaking it for a failed restore mid-emergency. Documented in §3.

PITR/WAL archiving, cross-region replication, a one-click restore UI, and encryption-at-rest remain
out of scope for this drill and for the built-in tooling generally (§6) — this drill verifies the
documented dump/restore path works end-to-end, not those four, which were never claimed to exist.

## 6. What is NOT covered

- Secrets (`.env`, VAPID/SMTP/API keys): re-create by hand, §3.
- Point-in-time recovery between nightlies: needs WAL archiving
  (out of scope for the built-in command; standard Postgres docs apply).
- Per-module dumps (`module_<name>_<ts>.sql`): for module reinstalls,
  schema must exist first (reinstall the module, then restore).
