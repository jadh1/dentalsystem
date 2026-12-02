# Automated Mailpit Integration Tests Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first automated test(s) that send a real email through `SMTPProvider` into the real Mailpit container and assert on it via Mailpit's own HTTP API — closing the gap where every existing email test talks to `ConsoleProvider` or a mock, never a real SMTP round-trip.

**Architecture:** One new pytest module hits `SMTPProvider.send()` pointed at the `mailpit` host, then polls Mailpit's REST API (`GET /api/v1/search`, `DELETE /api/v1/messages`) to confirm arrival and clean up. A session-scoped fixture pings Mailpit's web UI first and `pytest.skip()`s with a clear reason if unreachable — mirroring this repo's own existing precedent (the PDF-layout tests "skip without `pdftotext`", per `.github/workflows/ci.yml`'s own comment on that step) rather than TEST_DATABASE_URL's stricter "no fallback, hard failure" posture, which is reserved for the one mandatory-always dependency. CI gets Mailpit added as a native GitHub Actions `services:` container, identically shaped to the existing `postgres:` service block already in both `backend-test-shards` and `backend-test-migrations`.

**Tech Stack:** pytest + pytest-asyncio, httpx (already a dependency, used for the Mailpit API calls), `SMTPProvider` (`backend/app/core/email/providers/smtp.py`), Mailpit `axllent/mailpit:v1.34.0` (already pinned in `docker-compose.yml`).

**Spec:** Email Integration Plan (coordinator artifact, Dec 2 2026), section on SUB-D.

## Global Constraints

- No push, deploy, release tag, or production activation.
- This suite must never touch a real Resend account or real patient data — Mailpit only, synthetic addresses only (e.g. `test-<uuid>@dentisflow.invalid`).
- No credential exposure.
- No commit without separate explicit authorization beyond this plan's approval.
- Ruff/type-hints required; follow existing `backend/tests/` async pytest conventions.

## Investigation evidence (read before any task below)

- **Gap confirmed real**: `grep -rni "mailpit" backend/tests/` returns exactly one hit — a comment in `test_email_provider_production.py:253` noting this repo's own `.env` sets `EMAIL_PROVIDER=smtp` once Mailpit is up. Zero actual API usage anywhere in the test suite today.
- **Mailpit is not wired into CI at all.** `.github/workflows/ci.yml` has three `services:` blocks (lines ~57, ~119, ~180), all `postgres:15-alpine` — no `mailpit` entry anywhere in the file. The one place `docker compose` runs in CI is the separate browser-E2E job (`docker compose up -d db backend`, ~line 521) — it does not bring up `mailpit` either. Adding Mailpit to CI is therefore a real task in this plan (Task 1), not an assumption.
- **CI's existing `postgres:` services block is the pattern to mirror exactly** (`backend-test-shards` job, `.github/workflows/ci.yml` ~lines 55-68): `image:`, `env:`, `ports:`, `options: --health-cmd ...`. Mailpit's own healthcheck in `docker-compose.yml` uses `wget --spider -q http://localhost:8025/` — reuse that exact check as the GitHub Actions service `options` health-cmd (substituting `curl -f` or `wget` depending on what's available in the `ubuntu-latest` runner image; confirm `wget` is present, it is on `ubuntu-latest` by default).
- **Mailpit's SMTP port is `1025`, API/web port is `8025`** (`docker-compose.yml`: `ports: ["127.0.0.1:8025:8025"]`, no `1025` published to the host — only reachable from other containers today via `mailpit:1025`). CI's native `services:` containers are reachable from the job's `ubuntu-latest` runner via `localhost:<published-port>`, so both `1025` and `8025` need publishing in the CI service block (unlike the dev compose file, which deliberately keeps `1025` internal-only since only the `backend` container needs it — CI's runner process IS the thing sending SMTP directly, so it needs the port exposed; this is a legitimate difference from dev, not a security regression, since CI's Mailpit instance is itself ephemeral and Fargate/runner-local).
- **Mailpit REST API, confirmed via Mailpit's own docs/issue tracker**: `GET /api/v1/search?query=...` searches messages (query params include `to:`, `subject:`, etc. per Mailpit's query syntax); `DELETE /api/v1/messages` with a JSON body `{"IDs": [...]}` deletes specific messages by ID. **Known upstream footgun** (axllent/mailpit#765): if the DELETE body is missing or fails to decode, Mailpit deletes *every* message instead of erroring. Task 3's cleanup call must always send a well-formed `{"IDs": [...]}` body with the specific message ID(s) just asserted on — never a bare `DELETE /api/v1/messages` with no body — to avoid tripping this bug and wiping messages from other tests that may be using the same instance.
- **No test parallelism (xdist) risk found**: `backend/pyproject.toml`'s `addopts = "-m 'not alembic_roundtrip'"` has no `-n auto`/xdist flag, and the CI job uses its own 2-way *shard* split (`-p ci_shard --ci-shard-count=2 --ci-shard-index=N`), not in-process worker parallelism — each shard is a separate job with its own fresh `services:` container, so there is no risk of two tests racing against the same Mailpit instance concurrently. Still, Task 2's test uses a UUID-tagged subject line (not just recipient) when searching, so a stale message from a previous failed run can never be mistaken for the current run's message.
- **Skip-not-fail precedent already exists in this repo's own CI step comments**: "the documents tests extract text from rendered PDFs with poppler's `pdftotext` and skip without it, so a regression in the PDF layout would pass here unnoticed" (`.github/workflows/ci.yml`, the `pdftotext` install step's comment). This is the right precedent to follow for Mailpit specifically — an environment-dependent integration test, not a mandatory-always dependency like `TEST_DATABASE_URL` (which `conftest.py`/`db_safety.py` enforce with zero fallback, by design, because it's needed by *every* test in the suite). A clear `pytest.skip(reason=...)` when Mailpit is unreachable keeps local `pytest` runs working for a developer who hasn't run `docker-compose up mailpit`, while still being visible (not silent) in test output and always-on in CI once Task 1 lands.

## Review Focus

1. **Mailpit unreachable locally** (dev hasn't run `docker-compose up mailpit`) — must `pytest.skip()` with a clear, actionable reason, never error with a raw connection-refused traceback. Test in Task 2 (the fixture itself, exercised by every test that uses it).
2. **The known Mailpit delete-all-on-malformed-body bug** — cleanup must always send a well-formed `{"IDs": [...]}` body; a regression here would silently start wiping other tests' messages. Test in Task 3.
3. **Message not yet visible due to async delivery lag** — Mailpit normally stores messages near-instantly over local SMTP, but the test must poll with a short bounded retry (e.g. up to 2s, 100ms interval) rather than a single immediate check, to avoid flaking on CI runner jitter. Test in Task 2.
4. **A previous failed run's leftover message with the same recipient address** — the search query must include the UUID-tagged subject, not just the recipient, so a stale message can never be mistaken for the current run's. Test in Task 2.
5. **CI service added but healthcheck misconfigured** (e.g. wrong port, wrong health command) — the plan's own Task 1 must be verified by actually running the updated workflow (or `act`/local equivalent) once, not just inspecting the YAML, before calling it done.

---

### Task 1: Add Mailpit as a GitHub Actions service in CI

**Files:**
- Modify: `.github/workflows/ci.yml` (the `backend-test-shards` job's `services:` block, ~line 57, and `backend-test-migrations`'s, ~line 119, if the new test module is expected to run under either/both — confirm which job(s) `test_email_smtp_mailpit_integration.py` lands in once Task 2 names it, since `ci_shard` splits by test file across the two `backend-test-shards` matrix entries, not by job)

**Interfaces:**
- Produces: a reachable `mailpit` host at `localhost:1025` (SMTP) and `localhost:8025` (API) for any test in the same CI job.

- [ ] **Step 1: Add the `mailpit` service block**, mirroring the existing `postgres` block's shape exactly:

```yaml
      mailpit:
        image: axllent/mailpit:v1.34.0
        ports:
          - 8025:8025
          - 1025:1025
        options: >-
          --health-cmd "wget --spider -q http://localhost:8025/ || exit 1"
          --health-interval 10s
          --health-timeout 5s
          --health-retries 5
```

- [ ] **Step 2: Add `MAILPIT_HOST: localhost` / `MAILPIT_SMTP_PORT: 1025` / `MAILPIT_API_PORT: 8025` to the job's `env:` block**, so Task 2's fixture reads them the same way `DATABASE_URL`/`TEST_DATABASE_URL` are already read from CI `env:` rather than hardcoding `localhost` in test code.

- [ ] **Step 3: Verify the workflow YAML is valid** — `yamllint .github/workflows/ci.yml` (or equivalent already used by this repo's own CI lint step, if any — check for one before introducing a new tool).

- [ ] **Step 4: Commit** (prepared, not executed without separate explicit authorization beyond this plan's approval):

```bash
git add .github/workflows/ci.yml
git commit -m "ci: add Mailpit service for email integration tests"
```

---

### Task 2: Mailpit-reachability fixture + the real round-trip test

**Files:**
- Create: `backend/tests/test_email_smtp_mailpit_integration.py`
- Modify: `backend/tests/conftest.py` (add a session-scoped `mailpit_api` fixture, following the file's existing fixture style)

**Interfaces:**
- Consumes: `SMTPProvider` (`backend/app/core/email/providers/smtp.py` — `send(message: EmailMessage) -> EmailResult`, constructor `host`/`port`/`use_tls`/`default_from_email`/`default_from_name`, per the existing class).
- Produces: `mailpit_api` fixture — an `httpx.AsyncClient` bound to `http://{MAILPIT_HOST}:{MAILPIT_API_PORT}`, session-scoped, that calls `pytest.skip("Mailpit not reachable at {url} — run `docker-compose up mailpit` or set MAILPIT_HOST")` if a `GET /` healthcheck fails within a short timeout (e.g. 2s) at fixture setup.

- [ ] **Step 1: Write the fixture** in `conftest.py`:

```python
@pytest.fixture(scope="session")
async def mailpit_api() -> AsyncIterator[httpx.AsyncClient]:
    base_url = f"http://{os.environ.get('MAILPIT_HOST', 'localhost')}:{os.environ.get('MAILPIT_API_PORT', '8025')}"
    async with httpx.AsyncClient(base_url=base_url, timeout=2.0) as client:
        try:
            resp = await client.get("/")
            resp.raise_for_status()
        except httpx.HTTPError:
            pytest.skip(f"Mailpit not reachable at {base_url} — run `docker-compose up mailpit` or set MAILPIT_HOST/MAILPIT_API_PORT")
        yield client
```

- [ ] **Step 2: Write the failing test** `test_smtp_provider_real_delivery_round_trip`:

```python
@pytest.mark.asyncio
async def test_smtp_provider_real_delivery_round_trip(mailpit_api: httpx.AsyncClient) -> None:
    tag = str(uuid.uuid4())
    provider = SMTPProvider(
        host=os.environ.get("MAILPIT_HOST", "localhost"),
        port=int(os.environ.get("MAILPIT_SMTP_PORT", "1025")),
        use_tls=False,
        default_from_email="integration-test@dentisflow.invalid",
        default_from_name="Integration Test",
    )
    message = EmailMessage(
        to_email="recipient@dentisflow.invalid",
        subject=f"Mailpit round-trip {tag}",
        body_html="<p>hello</p>",
        body_text="hello",
    )
    result = await provider.send(message)
    assert result.status == EmailStatus.SUCCESS

    found = None
    for _ in range(20):  # up to ~2s at 100ms intervals
        resp = await mailpit_api.get("/api/v1/search", params={"query": f"subject:\"{tag}\""})
        resp.raise_for_status()
        data = resp.json()
        if data.get("messages"):
            found = data["messages"][0]
            break
        await asyncio.sleep(0.1)

    assert found is not None, f"message tagged {tag} never appeared in Mailpit"
    assert found["To"][0]["Address"] == "recipient@dentisflow.invalid"
    assert tag in found["Subject"]

    # Cleanup — always a well-formed body naming the specific ID, per
    # axllent/mailpit#765 (a missing/malformed DELETE body wipes everything).
    del_resp = await mailpit_api.request("DELETE", "/api/v1/messages", json={"IDs": [found["ID"]]})
    del_resp.raise_for_status()
```

(Confirm the exact response field names — `messages`, `ID`, `To`/`Address`, `Subject` — against Mailpit v1.34.0's actual `/api/v1/search` response shape by running this test interactively against a local `docker-compose up mailpit` before trusting the names above verbatim; Mailpit's JSON field casing has changed across versions historically.)

- [ ] **Step 3: Run it against a local Mailpit** (`docker-compose up -d mailpit`) and confirm it fails only on the *assertion*, not a connection error, before implementation — there is no "implementation" step here since `SMTPProvider` already exists; this task is pure test-writing. Once the fixture correctly skips with Mailpit down and passes with it up, this task is done.

- [ ] **Step 4: Run the full suite once** to confirm no interference with existing tests (`python -m pytest -v`), then with Mailpit intentionally stopped to confirm the skip path (`docker-compose stop mailpit && python -m pytest backend/tests/test_email_smtp_mailpit_integration.py -v` → 1 skipped, not 1 error).

- [ ] **Step 5: Commit** (prepared, not executed without separate explicit authorization):

```bash
git add backend/tests/test_email_smtp_mailpit_integration.py backend/tests/conftest.py
git commit -m "test: add real SMTP round-trip test against Mailpit"
```

---

**Deliberately out of scope**: a Resend-against-sandbox live test is SUB-A's own task, not this plan's — this plan covers only the SMTP/Mailpit transport. A second Mailpit test exercising `EmailService.send_templated()` end-to-end (template rendering + locale) rather than raw `SMTPProvider.send()` would be valuable but is a natural Task 3 for a future iteration, not required to close the specific gap this plan targets (zero tests touch the real transport at all) — noted here rather than silently expanded into this plan.
