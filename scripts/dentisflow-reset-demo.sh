#!/bin/bash
# Reset demo database and reseed. Daily cron + manual.
# Usage: COOLIFY_PROJECT=<id> CONFIRM_DEMO_RESET_TARGET=<id> /usr/local/bin/dentisflow-reset-demo.sh [es|en]
#
# This script lives on the demo host at /usr/local/bin/dentisflow-reset-demo.sh
# and is invoked by /etc/cron.d/dentisflow-reset-demo every night at 04:00.
# This file is the source of truth — see scripts/dentisflow-reset-demo.cron
# for the matching crontab. Deploy with:
#
#   scp scripts/dentisflow-reset-demo.sh     root@<host>:/usr/local/bin/
#   scp scripts/dentisflow-reset-demo.cron   root@<host>:/etc/cron.d/dentisflow-reset-demo
#   ssh root@<host> 'chmod +x /usr/local/bin/dentisflow-reset-demo.sh \
#                  && chmod 644 /etc/cron.d/dentisflow-reset-demo'
#
# This script is disabled by default — it requires THREE independent
# conditions to agree before it will touch anything, not one:
#   1. COOLIFY_PROJECT must be explicitly set (no hardcoded default).
#      A missing/typo'd value from a careless copy-paste is caught here,
#      before any container discovery is even attempted.
#   2. CONFIRM_DEMO_RESET_TARGET must be set to the SAME value as
#      COOLIFY_PROJECT — deliberate double-entry, the way a destructive
#      UI action asks for a typed confirmation rather than a single
#      click. A single wrong value in isolation (layer 1 alone) doesn't
#      protect against a value that is wrong but internally consistent;
#      requiring it twice does.
#   3. The discovered target's own backend container must independently
#      report DEMO_MODE=True (unchanged from the original script) —
#      verifying the actual target, not just the operator's two matching
#      inputs, genuinely is the disposable public demo.
set -euo pipefail

: "${COOLIFY_PROJECT:?COOLIFY_PROJECT must be set explicitly — no default. Refusing to run.}"
: "${CONFIRM_DEMO_RESET_TARGET:?CONFIRM_DEMO_RESET_TARGET must be set explicitly — no default. Refusing to run.}"
if [ "$CONFIRM_DEMO_RESET_TARGET" != "$COOLIFY_PROJECT" ]; then
  echo "ERROR: CONFIRM_DEMO_RESET_TARGET does not match COOLIFY_PROJECT — refusing to run. This double-entry check exists to catch a mistyped or stale project id before it touches the wrong host." >&2
  exit 1
fi

LANG_ARG="${1:-es}"
LOG_TAG="dentisflow-reset"
log() { logger -t "$LOG_TAG" -- "$*"; echo "[$(date -Is)] $*"; }

find_container() {
  docker ps -q \
    --filter "label=com.docker.compose.project=$COOLIFY_PROJECT" \
    --filter "label=com.docker.compose.service=$1" \
    --filter "status=running" | head -1
}

DB=$(find_container db)
BACK=$(find_container backend)
[ -z "$DB" ] && { log "ERROR: no db container"; exit 1; }
[ -z "$BACK" ] && { log "ERROR: no backend container"; exit 1; }

log "DB=$DB BACK=$BACK lang=$LANG_ARG"

# Third, independent signal beyond the two explicit-confirmation layers
# above: DEMO_MODE is the purpose-built flag for "this is the public demo
# instance" (docker-compose.coolify.yml sets it from NUXT_PUBLIC_DEMO_MODE;
# see backend/app/config.py). Fails closed: unreachable, non-boolean, or
# merely falsy output all abort.
DEMO_MODE=$(docker exec "$BACK" python -c "from app.config import settings; print(settings.DEMO_MODE)" 2>/dev/null || true)
if [ "$DEMO_MODE" != "True" ]; then
  log "ERROR: target backend container reports DEMO_MODE=${DEMO_MODE:-<unreachable>}, not True — refusing to wipe a database that isn't flagged as the disposable public demo."
  exit 1
fi

log "Step 1/4: drop schema public + recreate"
docker exec -i "$DB" psql -U dental -d dental_clinic -v ON_ERROR_STOP=1 <<'SQL'
DROP SCHEMA public CASCADE;
CREATE SCHEMA public;
GRANT ALL ON SCHEMA public TO dental;
GRANT ALL ON SCHEMA public TO public;
SQL

# Same command the container entrypoint runs: core heads plus the
# branches of installed modules (ADR 0020). Never `alembic upgrade head`
# (singular): one branch per module means multiple heads, and with
# `set -e` that would abort the script before Step 3 restarts the
# backend, leaving the running container on a dropped schema.
log "Step 2/4: dentisflow db upgrade"
docker exec "$BACK" python -m app.cli db upgrade

log "Step 3/4: restart backend (reconcile module registry)"
docker restart "$BACK" >/dev/null

HEALTH_PY='import urllib.request,sys
try:
    sys.exit(0 if urllib.request.urlopen("http://localhost:8000/health", timeout=2).status == 200 else 1)
except Exception:
    sys.exit(1)'

for i in $(seq 1 60); do
  if docker exec "$BACK" python -c "$HEALTH_PY" 2>/dev/null; then
    log "backend healthy after ${i}s"
    break
  fi
  sleep 1
done

log "Step 4/4: seed demo data (lang=$LANG_ARG)"
docker exec "$BACK" bash -c "PYTHONPATH=/app python /app/scripts/seed_demo.py --lang $LANG_ARG"

log "Reset+seed done"
