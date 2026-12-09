#!/bin/bash
# Roll back a production Dentisflow install to a previously published version.
# Usage: ./rollback-prod.sh <version>        e.g. ./rollback-prod.sh v1.4.2
#        ROLLBACK_CONFIRM=<version> ./rollback-prod.sh <version>   # non-interactive
#
# Run this from the same directory as docker-compose.prod.yml and .env —
# the documented "no repo clone" production layout (see that file's own
# header comment: operators curl both files down individually, they never
# check out this git repo on the server).
#
# Repoints DENTISFLOW_BACKEND_IMAGE / DENTISFLOW_FRONTEND_IMAGE at the
# requested tag (same registry/namespace the operator already configured
# — derived from the current values, never assumed), pulls those images,
# and restarts the stack. .env is backed up first; only the two image
# lines are rewritten, every other line (including comments and operator
# customization) is preserved untouched.

set -euo pipefail

if [ $# -ne 1 ]; then
  echo "Usage: $0 <version>   e.g. $0 v1.4.2" >&2
  exit 1
fi

TARGET="${1#v}" # normalize: accept with or without a leading 'v'
COMPOSE_FILE="docker-compose.prod.yml"
ENV_FILE=".env"

if [ ! -f "$COMPOSE_FILE" ]; then
  echo "ERROR: $COMPOSE_FILE not found in $(pwd) — run this from the production directory." >&2
  exit 1
fi
if [ ! -f "$ENV_FILE" ]; then
  echo "ERROR: $ENV_FILE not found in $(pwd) — nothing to roll back." >&2
  exit 1
fi

CURRENT_BACKEND="$(grep -E '^DENTISFLOW_BACKEND_IMAGE=' "$ENV_FILE" | tail -1 | cut -d= -f2-)"
CURRENT_FRONTEND="$(grep -E '^DENTISFLOW_FRONTEND_IMAGE=' "$ENV_FILE" | tail -1 | cut -d= -f2-)"
if [ -z "$CURRENT_BACKEND" ] || [ -z "$CURRENT_FRONTEND" ]; then
  echo "ERROR: DENTISFLOW_BACKEND_IMAGE / DENTISFLOW_FRONTEND_IMAGE are not both set in $ENV_FILE —" >&2
  echo "       nothing to derive the current registry/namespace from." >&2
  exit 1
fi

# Each is a full ref like ghcr.io/org/dentisflow-backend:2.0.0 — swap only
# the tag (everything after the last ':'), keep the registry/namespace
# exactly as already configured.
BACKEND_BASE="${CURRENT_BACKEND%:*}"
FRONTEND_BASE="${CURRENT_FRONTEND%:*}"
NEW_BACKEND="${BACKEND_BASE}:${TARGET}"
NEW_FRONTEND="${FRONTEND_BASE}:${TARGET}"

echo "This will roll back to version $TARGET:"
echo "  backend:  $CURRENT_BACKEND  ->  $NEW_BACKEND"
echo "  frontend: $CURRENT_FRONTEND  ->  $NEW_FRONTEND"
echo

if [ -n "${ROLLBACK_CONFIRM:-}" ]; then
  if [ "$ROLLBACK_CONFIRM" != "$TARGET" ]; then
    echo "ERROR: ROLLBACK_CONFIRM=\"$ROLLBACK_CONFIRM\" does not match the target version \"$TARGET\"." >&2
    exit 1
  fi
  echo "Non-interactive confirmation matched ($TARGET) — proceeding."
else
  read -r -p "Type the version above ($TARGET) to confirm, or anything else to abort: " TYPED
  if [ "$TYPED" != "$TARGET" ]; then
    echo "Aborted — no changes made."
    exit 1
  fi
fi

BACKUP=".env.bak.$(date +%Y%m%d%H%M%S)"
cp "$ENV_FILE" "$BACKUP"
echo "Backed up current $ENV_FILE to $BACKUP"

# Rewrite only the two image lines — a full regenerate from the example
# file would silently drop every other operator customization.
TMP_ENV="$(mktemp)"
awk -v new_b="DENTISFLOW_BACKEND_IMAGE=${NEW_BACKEND}" \
  -v new_f="DENTISFLOW_FRONTEND_IMAGE=${NEW_FRONTEND}" '
  /^DENTISFLOW_BACKEND_IMAGE=/  { print new_b; next }
  /^DENTISFLOW_FRONTEND_IMAGE=/ { print new_f; next }
  { print }
' "$ENV_FILE" >"$TMP_ENV"
mv "$TMP_ENV" "$ENV_FILE"

echo
echo "Pulling $TARGET images..."
docker compose -f "$COMPOSE_FILE" pull backend frontend

echo
echo "Restarting the stack on the new images..."
docker compose -f "$COMPOSE_FILE" up -d

echo
echo "Rollback to $TARGET complete. Previous $ENV_FILE saved at $BACKUP."
echo "Verify with: docker compose -f $COMPOSE_FILE ps"
