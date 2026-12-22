# ReportPortal installation — current state and resume instructions

**Status as of 2026-12-18: paused, not installed.** No ReportPortal container has ever been
created on this host. This document records exactly what's cached, why it was paused, and how to
resume or finish the install later without redoing the slow part.

## Why it's paused

The compose config lives at `/mnt/c/Docker/ReportPortal/docker-compose.yml` (pre-existing, not
created by this session — a real ReportPortal v6 deployment: Postgres + RabbitMQ + OpenSearch +
API/UI/jobs services, with the ML auto-analyzer deliberately excluded from this bring-up to keep
the footprint down on a host already running the DentisFlow dev stack).

Bringing it up (`docker compose up -d gateway postgres rabbitmq opensearch migrations ui api
jobs`, started 2026-12-18 14:02) ran for ~65 minutes. Measured throughput on the pull directly
(`/proc/net/dev` byte counters, two samples 15s apart): **~7.8 KB/s**. At that rate the remaining
images (OpenSearch alone is several hundred MB) would take many additional hours — this is a slow
link, not a stall (memory stayed flat the whole time, no OOM, no crash) and not something retrying
would fix. Paused with a graceful `SIGTERM` to the `docker compose up` process rather than killing
containers or removing anything, specifically so already-completed image layers stay cached.

## What's preserved

| Item | State |
|---|---|
| `docker-compose.yml`, `.env` | Untouched, still at `/mnt/c/Docker/ReportPortal/` |
| `postgres:17-alpine` image | **Cached** — 298MB, fully pulled |
| `rabbitmq:4.4.0-management` image | **Cached** — 283MB, fully pulled |
| `reportportal/migrations:6.0.0` image | **Cached** — 64.7MB, fully pulled |
| `reportportal/service-jobs:6.0.0` image | **Cached** — 686MB, fully pulled |
| `reportportal/service-ui:6.0.0` image | **Cached** — 92.4MB, fully pulled |
| `traefik:v3.7.19` (gateway) image | **Cached** — 192MB, fully pulled |
| `opensearchproject/opensearch:3.9.0` image | **Not yet pulled** — this is the larger of the two still missing |
| `reportportal/service-api` image | **Not yet pulled** |
| Containers | **None created** — the pull never reached the container-creation step |
| Volumes | **None created** — same reason; nothing to lose here |
| Non-DentisFlow containers stopped earlier to free RAM (`stockix-finance-mariadb/redis/claude-itest`) | Still **stopped, not removed** — `docker start <name>` brings each back exactly as it was |

Verify the cached images at any time with:

```bash
docker images --format "{{.Repository}}:{{.Tag}} {{.Size}}" | grep -iE "opensearch|rabbitmq|reportportal|postgres:17"
```

## How to resume

```bash
cd /mnt/c/Docker/ReportPortal
docker compose up -d gateway postgres rabbitmq opensearch migrations ui api jobs
```

Compose will reuse every already-cached image byte-for-byte (content-addressed local storage —
nothing re-downloads) and only needs to fetch what's still missing (`opensearch`, `api`, and
whatever `gateway` turns out to need). If network conditions are still this slow, consider:

- Running it as a detached background task and simply leaving it for however long it takes —
  nothing else on this host is blocked by it, and it was never resource-contentious (RAM stayed
  stable at 1-4GB available throughout; it's purely bandwidth-bound).
- Pulling the two remaining images individually first (`docker pull opensearchproject/opensearch:3.9.0`
  then `docker pull reportportal/service-api:6.0.0`) so a single bad connection on one image
  doesn't restart progress on the others if interrupted again.
- Re-measuring throughput before committing more wall-clock time
  (`r1=$(awk '/eth3/{print $2}' /proc/net/dev); sleep 15; r2=$(awk '/eth3/{print $2}' /proc/net/dev); echo $(( (r2-r1)/15 )) bytes/sec`)
  — `eth3` was the active interface in this sandbox; confirm with `ip route` if revisiting on a
  different host/session.

## Why this isn't blocking the rest of the QA program

The reporting/dashboard work (`scripts/qa/aggregate_execution_report.py`, the `qa-report` CI job,
and `scripts/qa/render_dashboard.py`) reads native pytest/Vitest/Playwright output directly and
has no dependency on ReportPortal. ReportPortal remains the long-term centralized-reporting target
once it's actually reachable; until then, the lightweight self-hosted dashboard is the working
substitute, not a stopgap that needs replacing later — see the original QA Engineering Assessment's
Decision D1 on this exact tradeoff.
