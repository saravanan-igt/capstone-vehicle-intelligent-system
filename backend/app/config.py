import os
from dataclasses import dataclass, field
from pathlib import Path


def assets_dir() -> Path:
    """Data, documents, models and vector store. Repository root locally; /app/assets in the container."""
    if os.getenv("ASSETS_DIR"):
        return Path(os.environ["ASSETS_DIR"])
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root if (repo_root / "data" / "raw").exists() else Path(__file__).resolve().parents[1] / "assets"


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():  # an empty value in .env means "use the default", never "false"
        return default
    return raw.strip().lower() in {"1", "true", "yes"}


def _opt(name: str) -> str | None:
    return os.getenv(name) or None


def _secret(name: str, default: str | None = None) -> str | None:
    """Reads NAME_FILE first (Kubernetes/Vault/Secrets Store CSI mounted secret), then NAME."""
    path = os.getenv(f"{name}_FILE")
    if path:
        return Path(path).read_text("utf-8").strip() or default
    return os.getenv(name) or default


DEV_SECRET_DEFAULT = "local-dev-only"
B2C_JWT_SECRET_DEFAULT = "dev-b2c-jwt-secret-local-only-32b!"


@dataclass(frozen=True)
class Settings:
    # demo | development | staging | production.
    # demo/development load demo login, seed data, and local stubs; production strips all demo features.
    app_env: str = field(default_factory=lambda: os.getenv("APP_ENV", "development").strip().lower())
    database_url: str = field(default_factory=lambda: _secret("DATABASE_URL", "sqlite:///./data/vla.db") or "")
    # Privileged owner connection for migrations, seed and the outbox relay; the runtime role is subject to RLS.
    database_admin_url: str | None = field(default_factory=lambda: _secret("DATABASE_ADMIN_URL"))
    migrate_on_startup: bool = field(default_factory=lambda: _bool("MIGRATE_ON_STARTUP", True))
    # "dev" trusts the X-Dev-User header from the BFF; never enable outside local demos. "oidc" validates JWTs.
    auth_mode: str = field(default_factory=lambda: os.getenv("AUTH_MODE", "dev"))
    dev_shared_secret: str = field(
        default_factory=lambda: _secret("DEV_BFF_SHARED_SECRET", DEV_SECRET_DEFAULT) or DEV_SECRET_DEFAULT)
    # Comma-separated "kid:base64(32-byte key)"; the first key encrypts, all keys decrypt (rotation).
    data_encryption_keys: str | None = field(default_factory=lambda: _secret("DATA_ENCRYPTION_KEYS"))
    customer_session_ttl_minutes: int = field(
        default_factory=lambda: int(os.getenv("CUSTOMER_SESSION_TTL_MINUTES", "480")))
    otp_ttl_seconds: int = field(default_factory=lambda: int(os.getenv("OTP_TTL_SECONDS", "300")))
    otp_max_attempts: int = field(default_factory=lambda: int(os.getenv("OTP_MAX_ATTEMPTS", "5")))
    otp_requests_per_hour: int = field(default_factory=lambda: int(os.getenv("OTP_REQUESTS_PER_HOUR", "5")))
    retention_days_unsanctioned: int = field(
        default_factory=lambda: int(os.getenv("RETENTION_DAYS_UNSANCTIONED", "180")))
    rate_limit_per_minute: int = field(default_factory=lambda: int(os.getenv("RATE_LIMIT_PER_MINUTE", "300")))
    auth_rate_limit_per_minute: int = field(
        default_factory=lambda: int(os.getenv("AUTH_RATE_LIMIT_PER_MINUTE", "20")))
    # Public base URL of this API (webhook callbacks, e-sign return links).
    api_public_url: str = field(default_factory=lambda: os.getenv("API_PUBLIC_URL", "http://127.0.0.1:8000"))
    # Platform-default providers; each lender may override them with its own integration credentials.
    smtp_host: str | None = field(default_factory=lambda: _opt("SMTP_HOST"))
    smtp_port: int = field(default_factory=lambda: int(os.getenv("SMTP_PORT", "587")))
    smtp_username: str | None = field(default_factory=lambda: _opt("SMTP_USERNAME"))
    smtp_password: str | None = field(default_factory=lambda: _secret("SMTP_PASSWORD"))
    smtp_from: str = field(default_factory=lambda: os.getenv("SMTP_FROM", "no-reply@vehicle-loan-advisor.local"))
    clamav_host: str | None = field(default_factory=lambda: _opt("CLAMAV_HOST"))
    clamav_port: int = field(default_factory=lambda: int(os.getenv("CLAMAV_PORT", "3310")))
    # local | s3 (S3 uses SSE-KMS when S3_KMS_KEY_ID is set).
    storage_backend: str = field(default_factory=lambda: os.getenv("STORAGE_BACKEND", "local").strip().lower())
    s3_bucket: str | None = field(default_factory=lambda: _opt("S3_BUCKET"))
    s3_prefix: str = field(default_factory=lambda: os.getenv("S3_PREFIX", "documents/"))
    s3_region: str | None = field(default_factory=lambda: _opt("AWS_REGION"))
    s3_endpoint_url: str | None = field(default_factory=lambda: _opt("S3_ENDPOINT_URL"))
    s3_kms_key_id: str | None = field(default_factory=lambda: _opt("S3_KMS_KEY_ID"))
    aws_secrets_manager_secret_id: str | None = field(default_factory=lambda: _opt("AWS_SECRETS_MANAGER_SECRET_ID"))
    aws_ses_from_email: str | None = field(default_factory=lambda: _opt("AWS_SES_FROM_EMAIL"))
    # Real-time AI stack configuration (LangChain, LangGraph, PyTorch, Hugging Face, Vector DB)
    vector_store_backend: str = field(
        default_factory=lambda: os.getenv("VECTOR_STORE_BACKEND", "local").strip().lower())
    qdrant_url: str | None = field(default_factory=lambda: _opt("QDRANT_URL"))
    qdrant_api_key: str | None = field(default_factory=lambda: _secret("QDRANT_API_KEY"))
    qdrant_collection: str = field(default_factory=lambda: os.getenv("QDRANT_COLLECTION", "vla_knowledge"))
    embedding_provider: str = field(
        default_factory=lambda: os.getenv("EMBEDDING_PROVIDER", "auto").strip().lower())
    hf_embedding_model: str = field(
        default_factory=lambda: os.getenv("HF_EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"))
    hf_api_token: str | None = field(default_factory=lambda: _secret("HF_API_TOKEN"))
    ai_orchestrator: str = field(default_factory=lambda: os.getenv("AI_ORCHESTRATOR", "langgraph").strip().lower())
    ml_model_backend: str = field(default_factory=lambda: os.getenv("ML_MODEL_BACKEND", "ensemble").strip().lower())
    # Snowflake Data Warehouse sync
    snowflake_enabled: bool = field(default_factory=lambda: _bool("SNOWFLAKE_ENABLED", False))
    snowflake_account: str | None = field(default_factory=lambda: _opt("SNOWFLAKE_ACCOUNT"))
    snowflake_user: str | None = field(default_factory=lambda: _opt("SNOWFLAKE_USER"))
    snowflake_password: str | None = field(default_factory=lambda: _secret("SNOWFLAKE_PASSWORD"))
    snowflake_warehouse: str = field(default_factory=lambda: os.getenv("SNOWFLAKE_WAREHOUSE", "VLA_ANALYTICS_WH"))
    snowflake_database: str = field(default_factory=lambda: os.getenv("SNOWFLAKE_DATABASE", "VLA_PROD"))
    snowflake_schema: str = field(default_factory=lambda: os.getenv("SNOWFLAKE_SCHEMA", "PUBLIC"))
    snowflake_role: str | None = field(default_factory=lambda: _opt("SNOWFLAKE_ROLE"))
    # B2C customer auth & subscriptions
    b2c_jwt_secret: str = field(
        default_factory=lambda: _secret("B2C_JWT_SECRET", B2C_JWT_SECRET_DEFAULT) or B2C_JWT_SECRET_DEFAULT)
    b2c_default_tenant_id: str = field(default_factory=lambda: os.getenv("B2C_DEFAULT_TENANT_ID", "t-northwind"))
    b2c_billing_provider: str = field(
        default_factory=lambda: os.getenv("B2C_BILLING_PROVIDER", "stripe").strip().lower())
    stripe_secret_key: str | None = field(default_factory=lambda: _secret("STRIPE_SECRET_KEY"))
    stripe_webhook_secret: str | None = field(default_factory=lambda: _secret("STRIPE_WEBHOOK_SECRET"))
    stripe_price_pass_30d: str | None = field(default_factory=lambda: _opt("STRIPE_PRICE_PASS_30D"))
    stripe_price_plus: str | None = field(default_factory=lambda: _opt("STRIPE_PRICE_PLUS"))
    stripe_price_pro: str | None = field(default_factory=lambda: _opt("STRIPE_PRICE_PRO"))
    razorpay_key_id: str | None = field(default_factory=lambda: _opt("RAZORPAY_KEY_ID"))
    razorpay_key_secret: str | None = field(default_factory=lambda: _secret("RAZORPAY_KEY_SECRET"))
    razorpay_webhook_secret: str | None = field(default_factory=lambda: _secret("RAZORPAY_WEBHOOK_SECRET"))
    # When a lender has no approved model of its own, fall back to the platform baseline model.
    allow_baseline_model: bool = field(default_factory=lambda: _bool("ALLOW_BASELINE_MODEL", True))
    # Officers can only sanction loans whose credit report and KYC were verified through the lender's providers.
    require_verification_for_sanction: bool = field(default_factory=lambda: _bool(
        "REQUIRE_VERIFICATION_FOR_SANCTION",
        os.getenv("APP_ENV", "development").strip().lower() not in {"demo", "development"}))
    sse_poll_seconds: float = field(default_factory=lambda: float(os.getenv("SSE_POLL_SECONDS", "2")))
    oidc_issuer: str | None = field(default_factory=lambda: _opt("OIDC_ISSUER"))
    oidc_audience: str | None = field(default_factory=lambda: _opt("OIDC_AUDIENCE"))
    oidc_jwks_url: str | None = field(default_factory=lambda: _opt("OIDC_JWKS_URL"))
    # Cognito access tokens carry token_use=access and client_id instead of aud.
    oidc_token_use: str | None = field(default_factory=lambda: _opt("OIDC_TOKEN_USE"))
    oidc_required_scope: str | None = field(default_factory=lambda: _opt("OIDC_REQUIRED_SCOPE"))
    redis_cache_url: str | None = field(default_factory=lambda: _opt("REDIS_CACHE_URL"))
    redis_queue_url: str | None = field(default_factory=lambda: _opt("REDIS_QUEUE_URL"))
    # "inline" runs OCR/extraction in the request (A13); "queue" uses the outbox + BullMQ worker.
    document_processing: str = field(default_factory=lambda: os.getenv("DOCUMENT_PROCESSING", "inline"))
    ai_daily_budget_per_tenant: int = field(
        default_factory=lambda: int(os.getenv("AI_DAILY_BUDGET_PER_TENANT", "500")))
    uploads_per_minute_per_tenant: int = field(
        default_factory=lambda: int(os.getenv("UPLOADS_PER_MINUTE_PER_TENANT", "10")))
    metrics_enabled: bool = field(default_factory=lambda: _bool("METRICS_ENABLED", True))
    json_logs: bool = field(default_factory=lambda: _bool("JSON_LOGS", False))
    worker_concurrency: int = field(default_factory=lambda: int(os.getenv("WORKER_CONCURRENCY", "2")))
    worker_metrics_port: int = field(default_factory=lambda: int(os.getenv("WORKER_METRICS_PORT", "9100")))
    gemini_api_key: str | None = field(default_factory=lambda: _secret("GEMINI_API_KEY"))
    gemini_model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-2.5-flash"))
    gemini_timeout_ms: int = field(default_factory=lambda: int(os.getenv("GEMINI_TIMEOUT_MS", "15000")))
    # Scanned-document OCR runs in-request and can take far longer than an explanation.
    gemini_document_timeout_ms: int = field(
        default_factory=lambda: int(os.getenv("GEMINI_DOCUMENT_TIMEOUT_MS", "150000")))
    document_storage_dir: str = field(default_factory=lambda: os.getenv("DOCUMENT_STORAGE_DIR", "./data/documents"))
    max_upload_bytes: int = field(default_factory=lambda: int(os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024))))
    ai_enabled: bool = field(default_factory=lambda: _bool("AI_ENABLED", True))
    seed_on_startup: bool = field(default_factory=lambda: _bool("SEED_ON_STARTUP", True))
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(o for o in os.getenv("CORS_ORIGINS", "").split(",") if o)
    )

    @property
    def is_demo(self) -> bool:
        return self.app_env in {"demo", "development"}

    @property
    def is_development(self) -> bool:
        return self.is_demo

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


def production_problems(s: Settings) -> list[str]:
    """Settings that are acceptable for a local demo but must never reach staging or production."""
    if s.is_demo:
        return []
    problems = []
    if s.app_env not in {"staging", "production"}:
        problems.append(f"APP_ENV must be demo, development, staging or production (got {s.app_env!r})")
    if s.auth_mode != "oidc":
        problems.append("AUTH_MODE must be 'oidc' (dev header authentication is for local demos only)")
    if s.dev_shared_secret == DEV_SECRET_DEFAULT or len(s.dev_shared_secret) < 32:
        problems.append("DEV_BFF_SHARED_SECRET must be a random value of at least 32 characters")
    if s.b2c_jwt_secret == B2C_JWT_SECRET_DEFAULT or len(s.b2c_jwt_secret) < 32:
        problems.append("B2C_JWT_SECRET must be a random value of at least 32 characters")
    if not s.data_encryption_keys:
        problems.append("DATA_ENCRYPTION_KEYS is required to encrypt personal data at rest")
    if s.database_url.startswith("sqlite"):
        problems.append("DATABASE_URL must point to PostgreSQL (SQLite is single-writer and has no RLS)")
    if "*" in s.cors_origins:
        problems.append("CORS_ORIGINS must not contain '*'")
    if s.app_env == "production":
        if s.seed_on_startup:
            problems.append("SEED_ON_STARTUP must be false in production (it loads synthetic demo lenders and users)")
        if s.storage_backend != "s3":
            problems.append("STORAGE_BACKEND must be 's3' in production (local disk is not replicated)")
        if s.vector_store_backend == "local":
            problems.append("VECTOR_STORE_BACKEND must be 'qdrant' or 'pgvector' in production")
        if not s.redis_cache_url or not s.redis_queue_url:
            problems.append("REDIS_CACHE_URL and REDIS_QUEUE_URL are required in production")
        if not s.api_public_url.startswith("https://"):
            problems.append("API_PUBLIC_URL must use https in production")
    return problems
