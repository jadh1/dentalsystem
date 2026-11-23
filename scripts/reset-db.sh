#!/bin/bash
# Reset database and run migrations
# Usage: ./scripts/reset-db.sh
#        RESET_DB_CONFIRM=<database name> ./scripts/reset-db.sh   # non-interactive
#
# Note: This only resets the schema. To seed demo data, run:
#   ./scripts/seed-demo.sh
#
# Safety (P0 incident, 2026-11-19 — see backend/app/core/db_safety.py for
# the test-fixture side of this same incident): this script permanently
# deletes every application table in whatever database the `db` compose
# service currently points at. It does not trust ENVIRONMENT or a
# database *name* alone — it resolves the database it is actually about
# to touch by querying Postgres directly, refuses an ENVIRONMENT=production
# target outright, and requires the operator to type back the exact
# resolved database name before anything destructive runs.

set -euo pipefail

# --- Resolve ENVIRONMENT (reject production outright, reject ambiguity) ---
ENV_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.env"
if [ ! -f "$ENV_FILE" ]; then
  echo "ERROR: $ENV_FILE not found — refusing to guess at environment configuration." >&2
  exit 1
fi
RESOLVED_ENVIRONMENT="$(grep -E '^ENVIRONMENT=' "$ENV_FILE" | tail -1 | cut -d= -f2- || true)"
RESOLVED_ENVIRONMENT="${RESOLVED_ENVIRONMENT:-development}"
if [ "$RESOLVED_ENVIRONMENT" = "production" ]; then
  echo "ERROR: ENVIRONMENT=production in $ENV_FILE. Refusing to run a destructive reset" >&2
  echo "       against a production-configured environment." >&2
  exit 1
fi

# --- Resolve the actual target by asking Postgres, not by trusting names ---
if [ -z "$(docker compose ps db --status running -q 2>/dev/null)" ]; then
  echo "ERROR: the 'db' compose service isn't running here — nothing to reset." >&2
  echo "       (docker compose up -d db)" >&2
  exit 1
fi

TARGET_IDENTITY="$(docker compose exec -T db psql -U "${POSTGRES_USER:-dental}" -d "${POSTGRES_DB:-dental_clinic}" -tA -c \
  "SELECT current_database() || '@' || coalesce(inet_server_addr()::text, 'local-socket') || ':' || coalesce(inet_server_port()::text, 'n/a');" 2>/dev/null || true)"
if [ -z "$TARGET_IDENTITY" ]; then
  echo "ERROR: could not connect to the 'db' service to resolve what it actually is —" >&2
  echo "       refusing to run a destructive reset against an unverified target." >&2
  exit 1
fi
TARGET_DB="${TARGET_IDENTITY%%@*}"

# --- Display the target plainly (no credentials involved — docker compose
#     exec authenticates inside the container, nothing here ever handles
#     a password) and require explicit confirmation ---
echo "This will PERMANENTLY DELETE every application table in:"
echo "  database:  $TARGET_IDENTITY"
echo "  compose project: $(docker compose config --format json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("name","?"))' 2>/dev/null || echo "?")"
echo

if [ -n "${RESET_DB_CONFIRM:-}" ]; then
  if [ "$RESET_DB_CONFIRM" != "$TARGET_DB" ]; then
    echo "ERROR: RESET_DB_CONFIRM=\"$RESET_DB_CONFIRM\" does not match the resolved database name \"$TARGET_DB\"." >&2
    exit 1
  fi
  echo "Non-interactive confirmation matched ($TARGET_DB) — proceeding."
else
  read -r -p "Type the database name above ($TARGET_DB) to confirm, or anything else to abort: " TYPED
  if [ "$TYPED" != "$TARGET_DB" ]; then
    echo "Aborted — no changes made."
    exit 1
  fi
fi

echo ""
echo "Resetting database..."

# Reset alembic version
docker compose exec -T db psql -U "${POSTGRES_USER:-dental}" -d "${POSTGRES_DB:-dental_clinic}" -c "DELETE FROM alembic_version;" 2>/dev/null || true

# Drop all tables (in correct order to handle foreign keys)
docker compose exec -T db psql -U "${POSTGRES_USER:-dental}" -d "${POSTGRES_DB:-dental_clinic}" << 'EOF'
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN (SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename != 'alembic_version')
    LOOP
        EXECUTE 'DROP TABLE IF EXISTS ' || quote_ident(r.tablename) || ' CASCADE';
    END LOOP;
END $$;
EOF

# Run migrations
docker compose exec -T backend python -m app.cli db upgrade

# Restart the backend so the module registry reconciles against the
# fresh schema. Without this, `core_module` stays empty until the next
# manual restart — which makes `/api/v1/modules/-/active` return no
# installed modules and the sidebar collapses to host-shell-only nav.
echo ""
echo "Restarting backend to reconcile module registry..."
docker compose restart backend >/dev/null
# Wait for FastAPI to finish lifespan startup (which runs the module
# registry reconcile) before we return — early callers would race it.
for i in {1..30}; do
  count=$(docker compose exec -T db psql -U "${POSTGRES_USER:-dental}" -d "${POSTGRES_DB:-dental_clinic}" -tA -c \
    "SELECT COUNT(*) FROM core_module WHERE state='installed';" 2>/dev/null | tr -d '[:space:]')
  if [ -n "$count" ] && [ "$count" -gt 0 ]; then
    echo "  registry reconciled ($count modules installed)"
    break
  fi
  sleep 1
done

echo ""
echo "Database reset complete!"
echo "Run ./scripts/seed-demo.sh to create demo data."
