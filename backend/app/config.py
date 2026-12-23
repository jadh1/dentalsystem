"""Application configuration via environment variables."""

import warnings
from pathlib import Path
from typing import ClassVar

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_KEY_LENGTH = 32

# Prefixes and names the root .env legitimately carries for its other two
# readers (docker compose interpolation, Nuxt). Anything outside this set
# that is not a Settings field is almost certainly a misspelled app
# setting, which ``extra="ignore"`` would otherwise swallow in silence.
FOREIGN_ENV_PREFIXES = (
    "POSTGRES_",
    "NUXT_",
    "DENTISFLOW_",
    "SEED_",
    "COMPOSE_",
    "VITE_",
    # db_test service credentials (docker-compose.yml) — never read via
    # Settings, only substituted into that service's own environment.
    "TEST_POSTGRES_",
    # Grafana container credentials (docker-compose.monitoring.yml) — never
    # read via Settings, only substituted into that service's environment.
    "GRAFANA_",
)
# FORWARDED_ALLOW_IPS is uvicorn's, not ours (#623): uvicorn reads it
# directly when --forwarded-allow-ips is absent, so it belongs in the
# templates without being a Settings field.
FOREIGN_ENV_KEYS = frozenset({"API_BASE_URL", "PUBLIC_URL", "PATH", "PWD", "FORWARDED_ALLOW_IPS"})


def unknown_env_keys(env_file: str | Path, declared: set[str]) -> list[str]:
    """Keys set in ``env_file`` that are neither app settings nor foreign.

    Pure and path-relative so it can be tested without constructing a
    ``Settings``; returns [] when the file is absent, which is the normal
    case in a container (no .env, only injected variables).
    """
    path = Path(env_file)
    if not path.is_file():
        return []
    # pydantic-settings matches .env keys case-insensitively (case_sensitive=False).
    declared_ci = {name.lower() for name in declared}
    found: list[str] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        if not key or key.lower() in declared_ci or key in FOREIGN_ENV_KEYS:
            continue
        if key.startswith(FOREIGN_ENV_PREFIXES):
            continue
        found.append(key)
    return sorted(set(found))


def warn_unknown_env_keys(env_file: str | Path, declared: set[str]) -> None:
    unknown = unknown_env_keys(env_file, declared)
    if unknown:
        warnings.warn(
            f"{env_file} sets keys this application does not declare: "
            f"{', '.join(unknown)}. They are ignored. If one of them is a misspelled "
            "setting, its value is not being applied.",
            stacklevel=2,
        )


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # Database
    DATABASE_URL: str
    # Dedicated, disposable database for the destructive pytest fixtures
    # in backend/tests/conftest.py (db_session does Base.metadata
    # create_all/drop_all per test). No fallback to DATABASE_URL — see
    # app/core/db_safety.py, which refuses to run those fixtures unless
    # this is set and verified distinct from DATABASE_URL (P0 incident,
    # 2026-11-19: a local pytest run with no such separation wiped the
    # shared dev database).
    TEST_DATABASE_URL: str | None = None

    # Security
    SECRET_KEY: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    # Session cookies (ADR 0023) are host-only by default, which is what a
    # single-host deployment and the e2e stack need. Split-host topologies
    # (app on demo.example.com, API on api-demo.example.com) set the shared
    # parent domain, e.g. ".example.com", so the browser sends the cookies
    # to both hosts and the app can read ``dp_csrf``.
    COOKIE_DOMAIN: str = ""
    # Sistema Tessera Sanitaria (sistema_ts module): the *test* service
    # (invioSS730pTest) presents a certificate issued by the private "Sogei
    # Certification Authority Test", which no public trust store carries, so
    # TLS verification fails until the operator points this at a PEM bundle
    # holding that CA (downloadable from the Sistema TS portal). Production
    # (invioSS730p) chains to a public CA and needs nothing. Empty = the
    # default certifi bundle.
    SISTEMA_TS_CA_BUNDLE: str = ""
    # Presenting a refresh token revoked less than this many seconds ago
    # (two tabs refreshing at once, a Nuxt error re-render) answers with the
    # live successor instead of burning the family (#421). 0 disables.
    REFRESH_REUSE_GRACE_SECONDS: int = 30
    ALGORITHM: str = "HS256"
    # Independent secret used to sign the public-budget verification
    # cookies (ADR 0006). Falls back to ``SECRET_KEY`` for local/dev
    # convenience, but production deploys must set it explicitly so a
    # leak of one key does not compromise the other.
    BUDGET_PUBLIC_SECRET_KEY: str = ""
    # Independent secret used to sign QR check-in tokens (agenda). Falls
    # back to ``SECRET_KEY`` for local/dev convenience, but production
    # deploys must set it explicitly so a printed token never shares a
    # key with the session tokens.
    AGENDA_PUBLIC_SECRET_KEY: str = ""

    # Environment
    ENVIRONMENT: str = "development"
    # Public demo instance: blocks operations that would lock out or break
    # the shared demo (user edits/removal, module install/uninstall/restart).
    DEMO_MODE: bool = False
    ALLOWED_ORIGINS: str = ""

    # Rate limiting
    LOGIN_RATE_LIMIT: str = "5/minute"
    REGISTER_RATE_LIMIT: str = "3/hour"

    # Leads module — public intake endpoint (/api/v1/leads/public/intake).
    # Only the request size ceiling lives here: it is an operator concern, not
    # a business decision. The daily cap is a per-clinic leads_settings column
    # edited at Settings → Integrations → "Formulario web" — deliberately not
    # an env var (two sources of truth guarantee a support call where the UI
    # says 200 and the process says 50).
    LEADS_INTAKE_MAX_BODY_KB: int = 8

    # whatsapp_kapso module — staged inbound webhook events
    # (whatsapp_kapso_inbound_events) carry the raw request body, which can
    # include patient message content. Once a row is fully processed
    # (status='done') and this many days old, its raw_body/headers are
    # redacted in place (cleared, not deleted) — the row itself (status,
    # timestamps, attempts, clinic_id) stays as an audit trail indefinitely.
    # 0 disables automatic redaction.
    WHATSAPP_KAPSO_INBOUND_RETENTION_DAYS: int = 30
    # Separate, longer-lived policy for rows that permanently failed
    # (exhausted max_attempts, so no longer retryable) — these still carry
    # the same patient-shaped raw_body and need deliberately more time for
    # an operator to review before redaction (a row still eligible for
    # retry is NEVER touched regardless of this setting). 0 disables.
    WHATSAPP_KAPSO_FAILED_EVENT_RETENTION_DAYS: int = 90
    # Central-credential architecture (2026-12-07 investigation, whatsapp_kapso
    # CLAUDE.md "Standing architecture note"): the platform's own Kapso
    # project API key + webhook signing secret, used only for clinics in
    # `centrally_managed` mode (WhatsappKapsoSettings.kapso_customer_id set).
    # A clinic's own api_key_encrypted always wins when set — this is never
    # read for a self-managed clinic. Empty = central onboarding unavailable;
    # self-managed clinics are completely unaffected either way.
    KAPSO_API_KEY: str = ""
    KAPSO_WEBHOOK_SECRET: str = ""
    # Where Kapso should reach THIS backend's own webhook endpoint from the
    # public internet — e.g. a real production API domain, or a dev tunnel
    # (ngrok/Cloudflare Tunnel) URL. Deliberately separate from `PUBLIC_URL`
    # (a Caddy/Coolify-only, frontend-facing site address that this app's
    # own Settings never reads, see FOREIGN_ENV_KEYS above): the backend's
    # own externally-reachable address can differ from the site's, and this
    # app has no other way to know it. Empty = automatic number-webhook
    # registration during central onboarding is skipped with a clear error,
    # never silently pointed at an unreachable localhost URL.
    KAPSO_WEBHOOK_BASE_URL: str = ""
    # Phase 4 ("fully managed WhatsApp" mandate): KapsoService
    # .provision_templates_for_clinic is fully implemented and tested, but
    # this flag gates whether _on_phone_number_created (and the dropped-
    # webhook recovery path) actually CALLS it once a clinic's onboarding
    # completes. False by default and must stay False until live template
    # submission is explicitly authorized for a real deployment — the
    # mechanism existing in code is not itself that authorization.
    WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES: bool = False

    # GitHub #389 — shared Dentisflow-owned WhatsApp sender, approved by
    # the product owner 2026-12-23 after Kapso's written confirmation
    # (Kapso's Terms permit it; Meta's own policy position is
    # unconfirmed — the risk is accepted knowingly, not resolved). This
    # flag is the explicit, separate authorization gate for actually
    # sending through a shared number — the same "mechanism built, flag
    # off" shape as WHATSAPP_KAPSO_AUTO_PROVISION_TEMPLATES above. False
    # by default; must stay False until a platform number is registered,
    # privacy/production-readiness safeguards are satisfied, and real
    # activation is separately authorized. `KapsoAdapter` checks this in
    # addition to (not instead of) the per-number `is_enabled` DB flag
    # and the clinic's own `WhatsappSharedSenderParticipation` row —
    # three independent gates must all agree before a shared-sender send
    # is even attempted.
    WHATSAPP_KAPSO_SHARED_SENDER_ENABLED: bool = False
    # Signs shared-sender secure action links (reply-attribution
    # mechanism — see whatsapp_kapso CLAUDE.md). Same
    # dedicated-key-required-in-production / dev-fallback convention as
    # BUDGET_PUBLIC_SECRET_KEY/AGENDA_PUBLIC_SECRET_KEY above — a
    # patient-facing link must never be signed with the staff-JWT key.
    WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY: str = ""

    # Monitoring stack (Stage B production infra). `/metrics` always
    # mounts the same way `/health` does — nothing scrapes it unless the
    # separate docker-compose.monitoring.yml overlay is also started
    # (docs/technical/monitoring.md) — but an operator who genuinely
    # wants it unmounted (e.g. a security policy forbidding any
    # unauthenticated introspection endpoint) can still flip this off.
    METRICS_ENABLED: bool = True

    # Testing
    TESTING: bool = False
    # RBAC source of truth (Phase 4 Batch 8), activated 2026-12-04. True:
    # require_permission and /me resolve through the DB-backed,
    # clinic-aware tables (roles/role_permissions/permissions/
    # clinic_role_overrides, issue #46), populated by the seed_rbac
    # seeder at every boot — and custom roles can now actually be
    # assigned to staff (_role_is_valid_for_clinic's gate). Also now the
    # only resolution path for organization-scoped roles (Batch 10,
    # ADR 0048) — org_admin/org_reporting_viewer have no legacy map to
    # fall back to, so this flip is also what makes those usable.
    #
    # Activated on explicit product instruction before the final
    # from-scratch full regression finished — not because that
    # regression failed, but because it hadn't completed yet (two prior
    # full attempts died from unrelated infrastructure issues: this
    # session's own concurrent test contention, then a mid-run container
    # rebuild — see RECONCILIATION_PROGRESS_LEDGER.md §6.52/§6.53/§6.54).
    # The decision to flip now rests on everything short of that one
    # end-to-end run: all 6 named prerequisites individually re-verified
    # against live source, 4 real bugs the flip originally surfaced
    # already found and fixed and re-verified in isolation, live
    # end-to-end manual verification against the running server, and
    # Batch 10's own org-scoped RBAC extension (built directly on this
    # path, no fallback) already passing its own 22 tests. A fourth full
    # regression is running in the background as this flips; if it finds
    # something real, that will be reported and this flag reconsidered
    # — the activation is not being presented as "regression-confirmed,"
    # it is "evidence-based, pending a still-running final check."
    # False reverts to the legacy static grant map; every RBAC_FROM_DB
    # call site was already built flag-aware either way.
    RBAC_FROM_DB: bool = True

    # Error tracking (Sentry protocol; self-hosted GlitchTip speaks it too).
    # Unset by default — the app runs without any error reporter. Set
    # SENTRY_DSN in the environment (never committed) to enable. No patient
    # data is attached: send_default_pii stays off and URLs are scrubbed,
    # see setup_error_tracking. Performance tracing is a separate opt-in
    # (0.0 = off): spans carry SQL statement text.
    SENTRY_DSN: str = ""
    SENTRY_TRACES_SAMPLE_RATE: float = 0.0

    # WebPush (notifications push channel). One VAPID pair per deployment:
    # set DENTISFLOW_VAPID_PRIVATE_KEY (PEM, env only) + DENTISFLOW_VAPID_SUBJECT
    # (mailto contact). Unset = push channel resolves nothing.
    DENTISFLOW_VAPID_PRIVATE_KEY: str = ""
    DENTISFLOW_VAPID_SUBJECT: str = "mailto:admin@localhost"

    # Module system
    DENTISFLOW_DEV_MODULE_SCAN: bool = True  # Fallback filesystem scan for dev
    # Host-mounted path where `frontend/modules.json` lives. The backend
    # writes this file whenever a module with a Nuxt layer is
    # installed/uninstalled so the Nuxt host picks up `extends` on next
    # build. docker-compose mounts `./frontend` → `/host_frontend`.
    DENTISFLOW_FRONTEND_ROOT: str = "/host_frontend"
    # Absolute path INSIDE the frontend container where
    # `backend/app/modules` is mounted (see docker-compose). The writer
    # uses this prefix when rendering layer paths in `modules.json` so
    # the frontend container can resolve them with `extends`. In
    # production (single container / bundled deploy) this can be set to
    # the same path the backend sees for modules, in which case no
    # translation happens.
    DENTISFLOW_MODULE_LAYERS_MOUNT: str = "/module_layers"
    # The backend-container path at which module packages live. Stripped
    # from absolute layer paths before the MOUNT prefix is applied. Rare
    # to override; exists for non-standard container layouts.
    DENTISFLOW_MODULE_PKG_ROOT: str = "/app/app/modules"

    # Storage configuration
    STORAGE_BACKEND: str = "local"
    STORAGE_LOCAL_PATH: str = "/app/storage"
    STORAGE_S3_BUCKET: str = ""
    STORAGE_S3_REGION: str = ""
    STORAGE_S3_ENDPOINT_URL: str = ""
    STORAGE_S3_ACCESS_KEY_ID: str = ""
    STORAGE_S3_SECRET_ACCESS_KEY: str = ""
    STORAGE_MAX_FILE_SIZE: int = 10 * 1024 * 1024  # 10MB

    # `db backup`'s own age public-key recipient (SB-5) — see
    # docs/workflows/backup-restore.md §2. Optional: unset means every
    # backup artifact stays plaintext-only, exactly as before this setting
    # existed. Never a secret itself (an age *public* key), so no encrypted
    # storage of this value is needed.
    BACKUP_AGE_RECIPIENT: str = ""
    STORAGE_ALLOWED_MIME_TYPES: str = "application/pdf,image/jpeg,image/png"

    @property
    def storage_allowed_mime_types_list(self) -> list[str]:
        """Parse allowed MIME types as list."""
        return [t.strip() for t in self.STORAGE_ALLOWED_MIME_TYPES.split(",")]

    # Default platform product identity — the single authoritative source
    # consumed by the FastAPI title, email default-fallback rendering, the
    # PDF footer builder, and (via the matching NUXT_PUBLIC_PRODUCT_NAME
    # compose mapping) the frontend. Falls back under per-clinic branding
    # overrides; never a second, independently-maintained literal.
    DENTISFLOW_PRODUCT_NAME: str = "Dentisflow"

    # Email configuration
    EMAIL_ENABLED: bool = True
    EMAIL_PROVIDER: str = "console"  # console, smtp, resend

    # SMTP configuration
    EMAIL_SMTP_HOST: str = "smtp.gmail.com"
    EMAIL_SMTP_PORT: int = 587
    EMAIL_SMTP_TLS: bool = True
    # SecretStr (not plain str): these are credentials, not merely
    # optional config — a stray `print(settings)`/repr, log statement, or
    # error response must never leak them. Read with
    # `.get_secret_value()` at the one call site that needs the real
    # value (app/core/email/service.py `_initialize`).
    EMAIL_SMTP_USER: SecretStr = SecretStr("")
    EMAIL_SMTP_PASSWORD: SecretStr = SecretStr("")

    # Resend (native HTTP API provider, EMAIL_PROVIDER=resend). Two
    # separate API keys by design (SUB-A plan, credential-scoping
    # correction): Resend supports a restricted "sending access" key
    # scope distinct from full/domain-management access.
    # RESEND_API_KEY is sending-only scoped and is the only credential
    # `ResendProvider.send()` ever reads. RESEND_DOMAINS_API_KEY is
    # full/domain-management scoped and is read only by the separate
    # domain-management client (SUB-K's `ResendDomainsClient`, not yet
    # built) — which falls back to RESEND_API_KEY when
    # RESEND_DOMAINS_API_KEY is left empty, so a deployment that hasn't
    # bothered to scope its keys separately still works. Keeping them as
    # two distinct settings (rather than one shared key) means a
    # deployment that *has* scoped them keeps its sending path
    # least-privileged: a leaked sending key can never touch domain/DNS
    # configuration.
    RESEND_API_KEY: SecretStr = SecretStr("")
    RESEND_DOMAINS_API_KEY: SecretStr = SecretStr("")
    RESEND_WEBHOOK_SECRET: SecretStr = SecretStr("")
    RESEND_SENDING_DOMAIN: str = ""
    # Recipient addresses a live Resend call is allowed to reach while
    # ENVIRONMENT is not "production" (enforced in `ResendProvider.send()`
    # itself, not just here) — the Global Constraint that no test/staging
    # run may ever email a real patient address through a live key. JSON
    # array syntax in .env (e.g. ["qa@dentisflow.test"]), matching
    # pydantic-settings' default env parsing for list fields — a literally
    # empty string here fails to parse, so an unset env var (falls back to
    # this `[]` default) is the correct way to leave it empty, not
    # `RESEND_TEST_RECIPIENT_ALLOWLIST=`.
    RESEND_TEST_RECIPIENT_ALLOWLIST: list[str] = []

    # Extensible, retirable versioned credential keyring (SUB-J task 3,
    # `app/core/email/encryption.py`). Adding a new key version is an
    # env var edit, never a code change: `EMAIL_ENCRYPTION_KEYRING=
    # '{"2": "...", "3": "..."}'` (JSON object, matching this project's
    # existing list-field convention above), keyed by the integer
    # version `encrypt_password`'s `v{N}:` prefix carries. Version 1 is
    # never looked up here — it always derives from `SECRET_KEY`
    # directly, the pre-existing scheme, so a brand-new deployment never
    # needs this var set at all.
    EMAIL_ENCRYPTION_KEYRING: dict[int, SecretStr] = {}
    # Which keyring entry new `encrypt_password` calls use. Defaults to
    # 1 (the pre-existing scheme) so a deployment that never touches
    # this feature is unaffected.
    EMAIL_ENCRYPTION_KEY_CURRENT_VERSION: int = 1
    # A version in this list makes `decrypt_password` raise
    # `RetiredKeyError` instead of succeeding — retirement is a
    # deliberate, auditable cutover an operator flips only after running
    # `app/cli/reencrypt_email_credentials.py`, never a passive side
    # effect of adding a new key.
    EMAIL_ENCRYPTION_RETIRED_VERSIONS: list[int] = []

    # Default sender. The address has no real-world default (see
    # DENTISFLOW_PRODUCT_NAME below and _validate_email_from_address):
    # "noreply@dentisflow.com" belonged to a different operator's real,
    # live domain, and silently sending as someone else's identity is
    # exactly what this placeholder exists to avoid. ``.invalid`` is the
    # IANA/RFC 2606-reserved TLD guaranteed to never resolve.
    EMAIL_FROM_ADDRESS: str = "noreply@dentisflow.invalid"

    @property
    def EMAIL_FROM_NAME(self) -> str:  # noqa: N802 - matches existing field-style access
        """Sender display name — always the canonical product identity.

        Not an independently-set field: a second, separately-maintained
        literal here would be exactly the "competing source of identity"
        the single DENTISFLOW_PRODUCT_NAME setting exists to prevent.
        """
        return self.DENTISFLOW_PRODUCT_NAME

    # calendar_sync module: Google Calendar / Microsoft Outlook OAuth
    # client credentials. Optional — empty-string defaults never raise at
    # import time; the module reports each provider as "not configured"
    # (and disables its Connect button) until an operator sets these from
    # that provider's own developer console. See
    # docs/technical/calendar_sync/overview.md "External setup" for the
    # exact Google Cloud / Microsoft Entra steps.
    GOOGLE_CALENDAR_CLIENT_ID: str = ""
    GOOGLE_CALENDAR_CLIENT_SECRET: str = ""
    # Must exactly match a redirect URI registered on the Google OAuth
    # client, e.g. https://your-instance.example.com/api/v1/calendar_sync/google/callback
    GOOGLE_CALENDAR_REDIRECT_URI: str = ""

    MICROSOFT_CALENDAR_CLIENT_ID: str = ""
    MICROSOFT_CALENDAR_CLIENT_SECRET: str = ""
    # "common" accepts both personal Microsoft accounts and work/school
    # accounts from any Entra tenant; set to a specific tenant id to
    # restrict the instance to one organization.
    MICROSOFT_CALENDAR_TENANT: str = "common"
    # Must exactly match a redirect URI registered on the Entra app
    # registration, e.g. https://your-instance.example.com/api/v1/calendar_sync/microsoft/callback
    MICROSOFT_CALENDAR_REDIRECT_URI: str = ""

    # Copilot / agentic layer (app/core/llm/). OpenAI, Anthropic, Gemini,
    # OpenRouter, Groq and Ollama are the live providers; per-clinic
    # `copilot_settings` overrides provider + model.
    OPENAI_API_KEY: str = ""
    ANTHROPIC_API_KEY: str = ""
    GEMINI_API_KEY: str = ""
    OPENROUTER_API_KEY: str = ""
    GROQ_API_KEY: str = ""
    # Ollama (self-hosted, keyless) - the OpenAI-compatible server root;
    # the provider appends `/v1`. The default hostname `ollama` matches no
    # bundled service, so run an Ollama service on that name or set this
    # to a reachable URL.
    OLLAMA_BASE_URL: str = "http://ollama:11434"
    # Dentisflow-managed AI (Architecture A, AI_OPENROUTER_CONFIGURATION_AND_
    # BUDGET_INVESTIGATION.md): one centrally funded OpenRouter account is
    # the credential this platform actually provisions for every
    # deployment, so it is the only provider a brand-new clinic's
    # lazy-created `copilot_settings` row (`CopilotSettingsService.
    # get_or_create`) can assume has a working key. Change this only
    # alongside whichever *_API_KEY this deployment centrally funds —
    # never point it at a provider with no forwarded credential (#root
    # cause of the Stage 1 defect: it named "openai" while only
    # OPENROUTER_API_KEY was ever forwarded).
    COPILOT_PROVIDER_DEFAULT: str = "openrouter"
    COPILOT_MODEL_CHAT_OPENAI: str = "gpt-5.4-mini"
    COPILOT_MODEL_CHAT_ANTHROPIC: str = "claude-sonnet-5"
    COPILOT_MODEL_CHAT_GEMINI: str = "gemini-3.5-flash"
    # GitHub #206: DeepSeek via the existing OpenRouter pass-through — any
    # model string works here already; this is just the fallback default.
    COPILOT_MODEL_CHAT_OPENROUTER: str = "deepseek/deepseek-v4.1-flash"
    COPILOT_MODEL_CHAT_GROQ: str = "llama-3.3-70b-versatile"
    COPILOT_MODEL_CHAT_OLLAMA: str = "llama3.1:8b"
    COPILOT_MAX_TOKENS: int = 4096
    COPILOT_REDACTION_DEFAULT: bool = True

    @property
    def allowed_origins_list(self) -> list[str]:
        """Parse ALLOWED_ORIGINS as comma-separated list."""
        if not self.ALLOWED_ORIGINS:
            return []
        return [origin.strip() for origin in self.ALLOWED_ORIGINS.split(",")]

    @model_validator(mode="after")
    def _validate_secret_key_strength(self) -> "Settings":
        """Reject a weak SECRET_KEY in production; warn everywhere else.

        SECRET_KEY signs JWTs and derives the Fernet key used to encrypt
        SMTP passwords and Veri*Factu tax certificates at rest (see
        GHSA-hcg9-cm67-2g8f) — a short/weak value compromises all three.
        A model_validator (not a field_validator on SECRET_KEY) is used
        because ENVIRONMENT is declared after SECRET_KEY, so a
        field_validator's `info.data` would not see it yet.
        """
        if len(self.SECRET_KEY) < MIN_SECRET_KEY_LENGTH:
            message = (
                f"SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} "
                "characters (see .env.example: openssl rand -hex 32)."
            )
            if self.ENVIRONMENT == "production":
                raise ValueError(message)
            warnings.warn(message, stacklevel=2)
        return self

    #: Public-session signing keys that must never fall back to the
    #: staff-JWT key in production (#538).
    PUBLIC_SECRET_KEYS: ClassVar[tuple[str, ...]] = (
        "BUDGET_PUBLIC_SECRET_KEY",
        "AGENDA_PUBLIC_SECRET_KEY",
        "WHATSAPP_KAPSO_SHARED_ACTION_SECRET_KEY",
    )

    @model_validator(mode="after")
    def _validate_public_secret_keys(self) -> "Settings":
        """Require dedicated public-session keys in production (#538).

        Patient-facing sessions (public budget links, QR check-in tokens)
        must never be signed with the staff-JWT key, so a production boot
        with a missing, blank, padded, or short public key fails here with
        an actionable message instead of serving the first patient a 500
        from a request-time check.
        """
        if self.ENVIRONMENT != "production":
            return self
        for name in self.PUBLIC_SECRET_KEYS:
            key = getattr(self, name, "") or ""
            stripped_key = key.strip()
            if not key:
                raise ValueError(
                    f"{name} is required in production: refusing to start with "
                    "public sessions bound to the staff-JWT SECRET_KEY."
                )
            if not stripped_key:
                raise ValueError(
                    f"{name} must not be blank or whitespace in production: "
                    "refusing to start with a signing key that has no entropy."
                )
            if key != stripped_key:
                raise ValueError(
                    f"{name} must not have leading or trailing whitespace in "
                    "production: validation and signing must see the same value."
                )
            if len(stripped_key) < MIN_SECRET_KEY_LENGTH:
                raise ValueError(
                    f"{name} must be at least {MIN_SECRET_KEY_LENGTH} characters "
                    "(see .env.example: openssl rand -hex 32)."
                )
        return self

    #: Sentinel placeholder values that must never reach production email
    #: sending — presence means the operator has not configured a real
    #: sender address yet.
    _UNCONFIGURED_EMAIL_FROM_ADDRESSES: ClassVar[tuple[str, ...]] = (
        "",
        "noreply@dentisflow.invalid",
    )

    @model_validator(mode="after")
    def _validate_email_from_address(self) -> "Settings":
        """Refuse to boot in production with no real sender address set.

        The safety mechanism here is a loud, app-level startup failure —
        not reliance on a downstream SMTP server bouncing an unconfigured
        or placeholder "From" address. Dev/test are unaffected: the local
        Mailpit catcher accepts any From address with nothing actually
        delivered outside its own container, so the placeholder is fine
        there and this check does not run for those environments.
        """
        if self.ENVIRONMENT != "production":
            return self
        if self.EMAIL_FROM_ADDRESS.strip() in self._UNCONFIGURED_EMAIL_FROM_ADDRESSES:
            raise ValueError(
                "EMAIL_FROM_ADDRESS is required in production: refusing to start "
                "with no sender address configured, or with the unconfigured "
                "placeholder still set (noreply@dentisflow.invalid)."
            )
        return self

    #: EMAIL_PROVIDER values this deployment actually knows how to send
    #: through. Anything else reaching production (a typo, or a value
    #: from a plan/doc that doesn't exist in code yet, e.g. "sendgrid")
    #: used to silently fall back to the console provider — in
    #: production that must be a boot failure, not a silent downgrade to
    #: no delivery (see complete production-boot validation, SUB-A plan
    #: task 1). Outside production, EmailService._initialize still
    #: degrades to console with a loud warning (#614) — unchanged.
    _RECOGNIZED_EMAIL_PROVIDERS: ClassVar[tuple[str, ...]] = ("console", "smtp", "resend")

    #: RESEND_API_KEY values that mean "not actually configured":
    #: genuinely empty, or still the literal placeholder text shipped in
    #: .env.example / .env.prod.example. A deployment that copy-pasted
    #: the example file without editing it must fail loudly in
    #: production, not boot with a non-functional key that merely looks
    #: present.
    _UNCONFIGURED_RESEND_API_KEYS: ClassVar[tuple[str, ...]] = (
        "",
        "your_resend_api_key_here",
    )

    @model_validator(mode="after")
    def _validate_email_provider_production_readiness(self) -> "Settings":
        """Complete production-boot validation for EMAIL_PROVIDER.

        Two checks, folded into one validator rather than duplicated:

        1. An EMAIL_PROVIDER value outside {console, smtp, resend} must
           refuse to boot in production — today's runtime code
           (EmailService._initialize) silently falls back to console for
           an unrecognized value, which is the correct degrade for
           dev/test but must be a loud boot failure in production.
        2. When EMAIL_PROVIDER=resend, RESEND_API_KEY must be a real,
           non-placeholder value in production: empty (never configured)
           and the literal .env.example/.env.prod.example placeholder
           string (copy-pasted without editing) both fail with distinct,
           actionable messages.
        3. When EMAIL_PROVIDER=resend and RESEND_SENDING_DOMAIN is set,
           EMAIL_FROM_ADDRESS's own domain must match it exactly. Found
           live, EA-4 app-path verification (2026-12-13): the two can
           silently drift (e.g. EMAIL_FROM_ADDRESS on one domain while
           RESEND_SENDING_DOMAIN names a different, actually-verified
           one) — Resend then rejects every send
           with a 403 "domain not verified" that this app's own
           ResendProvider previously misreported as an API-key auth
           failure (now distinguished — see
           app/core/email/providers/resend.py). A raw MCP/API-level check
           of the Resend account alone cannot catch this mismatch — only
           calling through this app's own EmailService does, which is
           why this is a boot-time check now instead of a first-send
           surprise.

        Bare EMAIL_PROVIDER=console in production is deliberately NOT a
        boot failure here: that was tried and reverted (see git history
        on #614 — "refuse production boot on console/unknown provider"
        followed by "loud-no-delivery instead of boot refusal") in favor
        of the current, documented maintainer decision — production
        boots, loud (ERROR-logged, metadata-only, reports FAILED) — which
        `test_console_provider_in_production_boots` /
        `test_console_send_in_production_is_metadata_only_and_failed`
        still cover. Only a value this app does not recognize at all is
        new ground for a boot failure.
        """
        if self.ENVIRONMENT != "production":
            return self

        if self.EMAIL_PROVIDER not in self._RECOGNIZED_EMAIL_PROVIDERS:
            raise ValueError(
                f"EMAIL_PROVIDER={self.EMAIL_PROVIDER!r} is not recognized "
                f"(must be one of {list(self._RECOGNIZED_EMAIL_PROVIDERS)}): "
                "refusing to start in production rather than silently "
                "falling back to the console provider with no delivery."
            )

        if self.EMAIL_PROVIDER == "resend":
            resend_api_key = self.RESEND_API_KEY.get_secret_value().strip()
            if not resend_api_key:
                raise ValueError(
                    "RESEND_API_KEY is required in production when "
                    "EMAIL_PROVIDER=resend: refusing to start with no "
                    "sending-scoped API key configured."
                )
            if resend_api_key in self._UNCONFIGURED_RESEND_API_KEYS:
                raise ValueError(
                    "RESEND_API_KEY still has its placeholder value from "
                    ".env.example/.env.prod.example: refusing to start in "
                    "production with a copy-pasted, non-functional key."
                )
            sending_domain = self.RESEND_SENDING_DOMAIN.strip()
            if sending_domain:
                from_domain = self.EMAIL_FROM_ADDRESS.rsplit("@", 1)[-1].strip()
                if from_domain.lower() != sending_domain.lower():
                    raise ValueError(
                        f"EMAIL_FROM_ADDRESS domain ({from_domain!r}) does not "
                        f"match RESEND_SENDING_DOMAIN ({sending_domain!r}): "
                        "Resend rejects every send with a 403 'domain not "
                        "verified' error unless the From address's domain is "
                        "exactly the domain verified in the Resend account. "
                        f"Set EMAIL_FROM_ADDRESS to an address at {sending_domain}, "
                        "or change RESEND_SENDING_DOMAIN to the domain "
                        "EMAIL_FROM_ADDRESS actually uses."
                    )
        return self

    #: Valid ENVIRONMENT values (#530). Anything else (a typo like
    #: "prod", "staging") fails fast at boot instead of silently
    #: degrading production-only behavior (docs, secure cookies,
    #: limiters) to development defaults.
    VALID_ENVIRONMENTS: ClassVar[tuple[str, ...]] = ("development", "test", "production")

    @model_validator(mode="after")
    def _validate_environment(self) -> "Settings":
        """Reject unknown ENVIRONMENT values at boot."""
        if self.ENVIRONMENT not in self.VALID_ENVIRONMENTS:
            raise ValueError(
                f"ENVIRONMENT must be one of {list(self.VALID_ENVIRONMENTS)}, "
                f"got {self.ENVIRONMENT!r}."
            )
        return self

    @model_validator(mode="after")
    def _validate_kapso_webhook_base_url(self) -> "Settings":
        """Normalize/validate KAPSO_WEBHOOK_BASE_URL once, at the single source.

        Empty stays empty (central onboarding's automatic webhook
        registration is simply skipped — see the field's own docstring).
        A non-empty value must be a real https:// URL: Kapso's webhook
        registration call is useless pointed at http:// or at a bare
        hostname, and failing loudly here — once — means every call site
        that builds a webhook URL from this value (currently
        ``service.py``'s ``_on_phone_number_created``) can trust it
        without its own re-validation. Trailing slashes are stripped so
        an f-string join never produces a doubled ``//``.

        Deliberately does NOT try to reject "temporary tunnel" URLs
        (ngrok/Cloudflare Tunnel/localtunnel/...) by pattern-matching known
        provider hostnames: that would be a brittle, easily-stale allowlist
        and would wrongly block a legitimate permanent custom domain that
        happens to look similar, while doing nothing for a tunnel service
        not yet on the list. A syntactically valid https:// URL does not
        prove the endpoint behind it is durable — a dev tunnel is a
        perfectly valid URL right up until it rotates. That durability
        question is answered by live evidence over time, not by the
        string's shape: the whatsapp_kapso connection-readiness mechanism
        (integration_health.py) is the authoritative place that must track
        actual webhook-delivery health with freshness decay, so a
        registration that goes stale (tunnel rotated, DNS changed) is
        surfaced as degraded by real evidence — never inferred up front
        from what the URL looks like.
        """
        value = self.KAPSO_WEBHOOK_BASE_URL.strip()
        if not value:
            self.KAPSO_WEBHOOK_BASE_URL = ""
            return self
        if not value.startswith("https://"):
            raise ValueError(
                "KAPSO_WEBHOOK_BASE_URL must start with https:// (Kapso must "
                "reach this backend from the public internet), or be left "
                f"empty to disable automatic webhook registration. Got: {value!r}"
            )
        self.KAPSO_WEBHOOK_BASE_URL = value.rstrip("/")
        return self

    @model_validator(mode="after")
    def _warn_about_unknown_env_keys(self) -> "Settings":
        """Name keys in ``.env`` that look like misspelled app settings.

        ``extra="ignore"`` is required because the root ``.env`` is shared
        with docker compose and Nuxt, but it also means a typo in an app
        setting is dropped without a word: write ``SENTRY_DNS`` and
        ``SENTRY_DSN`` stays empty, so error tracking is silently off and
        nothing says why. Boot still succeeds; this only reports, once,
        that a key was not recognised.
        """
        env_file = self.model_config.get("env_file")
        if env_file:
            warn_unknown_env_keys(env_file, set(type(self).model_fields))
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # The root .env serves three masters: docker compose interpolates it,
        # Nuxt reads NUXT_* from it, and this model reads it. pydantic-settings
        # v2 defaults to extra="forbid", so every key that exists for the other
        # two consumers made ``import app.config`` fail for anyone running the
        # backend locally — and .env.example itself ships four such keys
        # (POSTGRES_DB / POSTGRES_USER / POSTGRES_PASSWORD / API_BASE_URL), so
        # the documented `cp .env.example .env` + local-backend path was broken
        # on a clean checkout, not just on a customised .env.
        #
        # The container path is unaffected: it has no .env, only env vars
        # compose injects, and every one of those is a field here. Required
        # fields stay required and the production SECRET_KEY check is
        # untouched; only unknown keys are tolerated. The trade-off is that a
        # typo in an app setting is now ignored instead of raising, which is
        # the lesser failure next to not booting at all.
        extra="ignore",
    )


settings = Settings()
