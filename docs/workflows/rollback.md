# Rolling back a production release — Dentisflow

> **Audience:** operators running the published `docker-compose.prod.yml`
> stack (the "no repo clone" production layout — see that file's own
> header comment). If a release breaks something, this is how you get
> back to the previous one.

## What pins a release

`docker-compose.prod.yml` reads two environment variables for the images
it runs — `DENTISFLOW_BACKEND_IMAGE` and `DENTISFLOW_FRONTEND_IMAGE`, each
a **complete image reference including the tag** (e.g.
`ghcr.io/yourorg/dentisflow-backend:2.1.0`). There is no separate
`DENTISFLOW_VERSION` variable — the compose file fails immediately on
`up` if either is unset, so a stack that's running at all already has
both set to something real.

## Rolling back

```bash
curl -O https://raw.githubusercontent.com/jadh1/dentalsystem/main/scripts/rollback-prod.sh
chmod +x rollback-prod.sh
./rollback-prod.sh v1.4.2   # the version you're rolling back to
```

Run it from the same directory as `docker-compose.prod.yml` and `.env` —
it refuses to run anywhere else. It will:

1. Print the current and target image references for both services and
   ask you to re-type the target version to confirm (or set
   `ROLLBACK_CONFIRM=<version>` for non-interactive use, e.g. in a
   runbook/alert-response script).
2. Back up `.env` to `.env.bak.<timestamp>` first — every other line
   (comments, your own customization) is left untouched; only the two
   image lines are rewritten.
3. `docker compose pull` the target images, then `docker compose up -d`.

```bash
docker compose -f docker-compose.prod.yml ps   # confirm the new version is up
```

## If the rollback itself needs undoing

The script never deletes anything — restore the backup it made and
re-run `docker compose up -d`:

```bash
cp .env.bak.<timestamp> .env
docker compose -f docker-compose.prod.yml pull backend frontend
docker compose -f docker-compose.prod.yml up -d
```

## What this does not cover

- **Database migrations are not reversed.** Dentisflow's migrations are
  additive by convention; rolling back the application images while a
  newer migration has already run against the database is a case-by-case
  judgment call, not something this script attempts automatically. If a
  release's migration is the actual problem, restoring a database backup
  (see `docs/workflows/backup-restore.md`) is the real fix, not an image
  rollback.
- **Object storage** (S3-compatible media) is unaffected by an image
  rollback either way — nothing here touches it.
