# Monitoring stack (Stage B production infra)

Prometheus + Grafana + a Postgres exporter, as an opt-in overlay on top of
the main `docker-compose.yml`. Before this, the only observability this
repo had was the thin `/health`/`/health/ready`/`/health/detailed`
endpoints (`backend/app/main.py`) — no metrics history, no dashboards, no
alerting. This does not replace those health endpoints (orchestrators keep
using them for liveness/readiness) — it adds the layer above them: what
happened over the last hour, not just "is it up right now."

## What's included

| Component | Image | Purpose |
|---|---|---|
| `prometheus` | `prom/prometheus` | Scrapes and stores metrics, 15-day retention |
| `db-exporter` | `prometheuscommunity/postgres-exporter` | Postgres metrics (connections, transaction rate, database size) |
| `grafana` | `grafana/grafana` | Dashboards, auto-provisioned (no manual setup) |

The backend itself exposes `GET /metrics` (Prometheus text exposition
format) via `prometheus-fastapi-instrumentator`, gated by
`METRICS_ENABLED` (`app/config.py`, default `true`) — mounted the same way
`/health` always is, regardless of whether anything is actually scraping
it. Standard HTTP metrics only for now: request count, latency histogram,
in-flight requests, labeled by method/handler/status. `/health`,
`/health/ready`, `/health/detailed`, and `/metrics` itself are excluded
from the metrics they'd otherwise spam (a scraper polling every 15s would
dominate the series for its own endpoint).

## Starting it

```bash
docker-compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d
```

Kept as a separate overlay file, not merged into `docker-compose.yml`, on
purpose: this dev environment is already memory-constrained (see root
`CLAUDE.md`'s documented local Docker memory override) — three more
containers should never start just because someone ran a bare
`docker-compose up`.

- **Grafana**: http://localhost:3300 — `admin` / `${GRAFANA_ADMIN_PASSWORD:-admin}`.
  Change the password in `.env` for anything beyond local use;
  `GF_USERS_ALLOW_SIGN_UP` is already off.
- **Prometheus**: http://localhost:9090 — the raw query UI, useful for
  testing a PromQL expression before putting it in a dashboard panel.

Both the "Prometheus" datasource and the starter "Dentisflow — Backend
Overview" dashboard are auto-provisioned from
`monitoring/grafana/provisioning/` — nothing to click through manually.

## The starter dashboard

`monitoring/grafana/provisioning/dashboards/json/dentisflow-overview.json`:
request rate by handler, 5xx error ratio, p50/p95/p99 latency (via the
high-resolution, unlabeled `http_request_duration_highr_seconds` —
confirmed against live `/metrics` output, not assumed; the per-handler
`http_request_duration_seconds` has only 4 buckets, too coarse for
quantile math), backend process memory, Postgres active connections,
Postgres transaction rate, Postgres database size, and an up/down stat
panel for both scrape targets. It's a starting point, not a finished SRE
dashboard — add panels as real incidents teach you what you actually
needed to see.

## Extending it

- **New backend metrics**: `prometheus-fastapi-instrumentator` supports
  custom `Info`/`Counter`/`Gauge`/`Histogram` instrumentations beyond the
  default HTTP ones — e.g. a gauge for `dispatch_outbox`'s queue depth
  (`notifications` module), or per-provider email send latency. Add them
  near the `Instrumentator()` call in `app/main.py`; they show up at
  `/metrics` immediately, no Prometheus-side config change needed (just a
  new Grafana panel to actually look at them).
- **Alerting**: not configured yet. Prometheus's own Alertmanager isn't
  part of this overlay — adding it is a separate, deliberate decision
  (who gets paged, on what channel) rather than something to wire up
  silently as a side effect of this change.
- **Production**: this overlay is dev-oriented (ports published directly
  on the host, default credentials). A real production deployment needs
  its own variant — reverse-proxied Grafana behind auth, Prometheus not
  directly internet-facing, a real `GRAFANA_ADMIN_PASSWORD`, and likely
  object-storage-backed long-term metrics retention instead of the local
  `prometheus_data` volume. `docker-compose.prod.yml`/
  `docker-compose.coolify.yml` are the existing precedent for how this
  repo structures a production-specific compose variant; a
  `docker-compose.monitoring.coolify.yml` following the same pattern as
  `monitoring/uptime-kuma.coolify.yml` is the natural next step once that
  deployment decision is actually made — not built here speculatively.
- **APM / tracing**: this is metrics only, not distributed tracing. The
  backend already carries `opentelemetry-api` as a transitive dependency
  (FastAPI's own native-telemetry ASGI middleware, see `pyproject.toml`'s
  comment on that pin) but nothing exports spans anywhere today. Wiring a
  real OTLP exporter (Tempo, Jaeger, or a vendor) is a separate, larger
  piece of work than this one — flagged here as the explicit gap, not
  silently folded into "monitoring is done."

## Verification performed

Fully verified live, end to end, not just configuration-checked:

- `docker-compose -f docker-compose.yml -f docker-compose.monitoring.yml config` —
  valid merged compose config, no schema errors.
- `GET /metrics` on the real running backend returns genuine Prometheus
  exposition text. Every metric name this dashboard queries was confirmed
  directly against that live output before being used — two were wrong on
  the first pass and corrected: `http_request_duration_seconds_bucket`
  has only 4 coarse buckets (fine for per-handler breakdowns, too coarse
  for accurate quantiles), so the latency panel uses the library's
  dedicated high-resolution `http_request_duration_highr_seconds_bucket`
  instead (no `handler`/`method` labels, by design — that's the
  trade-off); `http_requests_inprogress` doesn't exist in this version at
  all, so that panel was replaced with `process_resident_memory_bytes`
  (confirmed to exist).
- `docker-compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d`
  — all three containers started healthy.
- Prometheus (`GET /-/healthy`): healthy. `GET /api/v1/targets`: all three
  scrape targets (`dentisflow-backend`, `postgres`, `prometheus`) report
  `up`, zero errors.
- Every Postgres metric the dashboard queries
  (`pg_stat_activity_count`, `pg_stat_database_xact_commit`,
  `pg_stat_database_xact_rollback`, `pg_database_size_bytes`) confirmed
  present via a live Prometheus query, with the exact label shape
  (`datname`, `state`, …) the dashboard's `legendFormat`s assume.
- Grafana (`GET /api/health`): healthy. `GET /api/datasources`: the
  "Prometheus" datasource is auto-provisioned, pointed at `http://prometheus:9090`.
  `GET /api/search?type=dash-db`: the "Dentisflow — Backend Overview"
  dashboard is auto-loaded into its own "Dentisflow" folder — no manual
  import step.
- Queried `up` through Grafana's own datasource proxy
  (`/api/datasources/proxy/1/api/v1/query`), not directly against
  Prometheus — confirming the full chain (Grafana → provisioned
  datasource → Prometheus → scraped targets) actually works, not just
  that each piece independently starts.

**Not yet exercised**: real production load (the dashboard has only ever
seen a handful of manually-triggered requests in this dev environment,
so the rate()/histogram_quantile() panels have minimal data to render
against) and the production-specific concerns listed above (reverse
proxy, auth, retention) — this verification covers "the stack works",
not "the stack is production-hardened".
