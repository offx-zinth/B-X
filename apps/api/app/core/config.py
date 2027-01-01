"""Environment-based configuration.

The AI layer is provider-agnostic: no application code imports a vendor SDK
directly. Select a provider and model purely through the environment.
"""
from urllib.parse import urlsplit

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # --- runtime ---
    ENV: str = "development"

    # --- storage / graph ---
    DATABASE_URL: str = "postgresql://xray:xray@localhost:5432/xray"
    DATABASE_POOL_SIZE: int = 20
    DATABASE_MAX_OVERFLOW: int = 10
    DATABASE_POOL_TIMEOUT: int = 30
    USE_PGBOUNCER: bool = False
    # compat (xray_store JSONB) vs normalized (relational tables). Flip after
    # scripts/backfill_normalized.py --verify reports MISMATCH 0.
    XRAY_READ_MODE: str = "compat"
    NEO4J_URI: str = "bolt://localhost:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = "xraypass"

    # --- auth & secrets ---
    JWT_SECRET: str = "dev-secret-change-me"
    JWT_ALG: str = "HS256"
    JWT_PRIVATE_KEY: str = ""
    JWT_PUBLIC_KEY: str = ""
    JWT_ACCESS_MINUTES: int = 30
    JWT_REFRESH_DAYS: int = 7
    COOKIE_SECURE: bool = False
    COOKIE_DOMAIN: str = ""
    SECRET_ENCRYPTION_KEY: str = ""
    METRICS_TOKEN: str = ""
    ALLOW_LOCAL_CONNECTORS: bool = False
    APP_URL: str = "http://localhost:3000"

    # --- platform-owned 1-click OAuth apps (zero customer API-key hunting) ---
    COMPOSIO_API_KEY: str = ""
    OAUTH_REDIRECT_BASE_URL: str = ""
    OAUTH_SHOPIFY_CLIENT_ID: str = ""
    OAUTH_SHOPIFY_CLIENT_SECRET: str = ""
    OAUTH_STRIPE_CLIENT_ID: str = ""
    OAUTH_STRIPE_CLIENT_SECRET: str = ""
    OAUTH_HUBSPOT_CLIENT_ID: str = ""
    OAUTH_HUBSPOT_CLIENT_SECRET: str = ""
    OAUTH_ZOHO_CLIENT_ID: str = ""
    OAUTH_ZOHO_CLIENT_SECRET: str = ""
    OAUTH_QUICKBOOKS_CLIENT_ID: str = ""
    OAUTH_QUICKBOOKS_CLIENT_SECRET: str = ""
    OAUTH_XERO_CLIENT_ID: str = ""
    OAUTH_XERO_CLIENT_SECRET: str = ""

    # --- Cashfree Subscriptions billing (UPI AutoPay · eNACH · Cards) ---
    CASHFREE_CLIENT_ID: str = ""
    CASHFREE_CLIENT_SECRET: str = ""
    CASHFREE_ENV: str = "sandbox"
    CASHFREE_API_VERSION: str = "2025-01-01"

    # --- Transactional Email (Resend API or SMTP) ---
    RESEND_API_KEY: str = ""
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    EMAIL_FROM: str = "B-X Nexus <no-reply@bxnexus.com>"

    # --- ingest hardening / object storage ---
    # CLAMAV_HOST unset -> scan_malware() fails open (dev/test).
    # Production: "clamav:3310".
    CLAMAV_HOST: str = ""
    S3_BUCKET: str = "xray-uploads"
    S3_ENDPOINT: str = ""
    XRAY_SPOOL_DIR: str = "/tmp/xray-spool"

    # --- frontend / CORS ---
    # Comma-separated origins for production deployments behind a real domain.
    ALLOWED_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"

    # --- AI provider abstraction ---
    # LLM_PROVIDER: groq | gemini | openai | none (deterministic offline fallback)
    LLM_PROVIDER: str = "gemini"
    LLM_MODEL: str = "gemma-4-31b-it"
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = ""
    LLM_TIMEOUT: int = 60
    LLM_MAX_TOOL_ROUNDS: int = 6
    # Context budget: how much graph the model may see at once. Keeps the
    # prompt small and grounded instead of dumping the whole graph.
    LLM_MAX_CONTEXT_NODES: int = 60
    LLM_TEMPERATURE: float = 0.0

    # Provider-specific keys (used when LLM_API_KEY is unset)
    GROQ_API_KEY: str = ""
    GEMINI_API_KEY: str = ""
    # Backwards-compatible with the previous OpenAI-only settings.
    OPENAI_BASE_URL: str = ""
    OPENAI_API_KEY: str = ""

    model_config = {"extra": "ignore"}

    def validate_runtime(self) -> None:
        """Reject insecure or non-durable configuration in production."""
        if self.ENV.strip().lower() not in {"production", "prod"}:
            return

        if self.JWT_ALG.upper() in {"HS256", "HS384", "HS512"}:
            if len(self.JWT_SECRET.encode()) < 32 or self.JWT_SECRET in {
                "dev-secret-change-me",
                "dev-secret-local-check",
            }:
                raise RuntimeError("Production requires a unique JWT_SECRET of at least 32 bytes.")
        elif self.JWT_ALG.upper() not in {"RS256", "ES256", "EDDSA"}:
            raise RuntimeError("Production JWT_ALG must use a supported asymmetric or HMAC algorithm.")
        elif not self.JWT_PRIVATE_KEY or not self.JWT_PUBLIC_KEY:
            raise RuntimeError("Production asymmetric JWT signing requires private and public keys.")

        if not self.COOKIE_SECURE:
            raise RuntimeError("Production requires COOKIE_SECURE=true.")
        if not self.SECRET_ENCRYPTION_KEY or len(self.SECRET_ENCRYPTION_KEY.encode()) < 32:
            raise RuntimeError("Production requires an independent SECRET_ENCRYPTION_KEY of at least 32 bytes.")
        if self.SECRET_ENCRYPTION_KEY == self.JWT_SECRET:
            raise RuntimeError("SECRET_ENCRYPTION_KEY must be independent from JWT_SECRET.")
        origins = [urlsplit(origin.strip()) for origin in self.ALLOWED_ORIGINS.split(",") if origin.strip()]
        if not origins or any(
            origin.scheme != "https"
            or not origin.hostname
            or origin.hostname in {"localhost", "127.0.0.1", "::1"}
            for origin in origins
        ):
            raise RuntimeError("Production ALLOWED_ORIGINS must contain only HTTPS origins.")
        app_url = urlsplit(self.APP_URL)
        if (
            app_url.scheme != "https"
            or not app_url.hostname
            or app_url.hostname in {"localhost", "127.0.0.1", "::1"}
        ):
            raise RuntimeError("Production APP_URL must be a non-localhost HTTPS URL.")
        database = urlsplit(self.DATABASE_URL)
        if not database.hostname or database.username in {"xray", "postgres", "root"}:
            raise RuntimeError("Production requires DATABASE_URL using a configured non-superuser role.")


settings = Settings()


def resolved_key() -> str:
    if settings.LLM_API_KEY:
        return settings.LLM_API_KEY
    prov = (settings.LLM_PROVIDER or "").strip().lower()
    if prov == "groq":
        return settings.GROQ_API_KEY
    if prov in ("gemini", "google", "vertex"):
        return settings.GEMINI_API_KEY
    return settings.OPENAI_API_KEY


def resolved_base_url() -> str:
    if settings.LLM_BASE_URL:
        return settings.LLM_BASE_URL
    prov = (settings.LLM_PROVIDER or "").strip().lower()
    if prov == "groq":
        return "https://api.groq.com/openai/v1"
    if prov == "openai":
        return settings.OPENAI_BASE_URL
    return ""
