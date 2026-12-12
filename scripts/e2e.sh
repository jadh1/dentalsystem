#!/bin/bash
# Run the Playwright browser E2E suite against the live dev stack.
#
# Requirements:
#   - the full stack is up (backend, frontend, db) via `docker compose up -d`
#     — for a stable run start the frontend with devtools off, or Vite
#     devtools full-page reloads abort Playwright navigation (#260):
#       NUXT_DEVTOOLS=false docker compose up -d frontend
#   - for a full accessibility.spec.ts run against all 128 routes in
#     tests/e2e/route-catalog.ts (SA-10): every module installed FIRST
#     (most ship auto_install=False, so ambient dev state only has a
#     fraction active) and migrations applied, THEN demo data seeded
#     — seed_demo.py's per-module blocks are gated on install state at
#     seed time, so installing after seeding misses them:
#       docker compose exec -T backend python -m app.cli modules install-all
#       docker compose restart backend
#       docker compose exec -T backend python -m app.cli db upgrade
#   - demo data is seeded (./scripts/seed-demo.sh)
#   - multi-clinic fixture for clinic-switching.spec.ts / the RTL
#     describe in responsive-rtl.spec.ts:
#       docker compose exec -T backend python scripts/seed_second_demo_clinic.py
#   - Playwright browsers installed on host:
#       (cd frontend && npx playwright install chromium)
#
# Usage:
#   ./scripts/e2e.sh                # full suite
#   ./scripts/e2e.sh rbac           # single file (filter passes to playwright)
#   ./scripts/e2e.sh --ui           # open the Playwright UI
#
# Runs on the host (not inside the frontend container) because the
# container is Alpine and Playwright's precompiled Chromium expects
# glibc. The suite targets http://localhost:3000 / :8000 by default.

set -e

cd "$(dirname "$0")/.."

echo "Waiting for http://localhost:3000 to respond..."
until [ "$(curl -s -o /dev/null -w "%{http_code}" http://localhost:3000/login)" = "200" ]; do
  sleep 2
done

echo "Running Playwright E2E..."
cd frontend && npx playwright test "$@"
