"""12-factor typed configuration using Pydantic Settings."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables and optional .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "EWS Control Plane"
    app_env: Literal["development", "staging", "production", "test"] = "development"
    app_debug: bool = True
    app_api_prefix: str = "/api/v1"
    app_allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://localhost:3001"]
    )

    # Database
    database_url: str = (
        "postgresql+asyncpg://ews_cp:ews_cp_dev_password@localhost:5432/ews_control_plane"
    )
    database_echo: bool = False
    database_pool_size: int = 10
    database_max_overflow: int = 20

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_enabled: bool = True

    # Auth & Security
    auth_allow_dev_tokens: bool = True
    auth_dev_jwt_secret: str = "dev-only-change-me-min-32-chars-secret-key-001"  # noqa: S105
    auth_status_jwt_secret: str = "dev-only-change-me-min-32-chars-status-key-002"  # noqa: S105
    entra_ops_tenant_id: str = ""
    entra_ops_audience: str = ""
    entra_ops_jwks_url: str = ""

    # Encryption & Ed25519 Entitlement Signing
    envelope_encryption_key: str = ""
    entitlement_signing_kid: str = "ews-ed25519-dev-1"
    entitlement_signing_private_key_pem: str = ""

    # OTP & Rate Limiting
    otp_ttl_seconds: int = 600
    otp_max_attempts: int = 5
    otp_resend_cooldown_seconds: int = 60

    # Object Storage (Phase 3+)
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"  # noqa: S105
    s3_bucket_name: str = "ews-control-plane-vault"

    # Workflows, Data Plane & Billing (Phase 2+)
    temporal_enabled: bool = False
    temporal_address: str = "localhost:7233"
    temporal_namespace: str = "default"
    temporal_task_queue: str = "ews-control-plane-tasks"
    nats_url: str = "nats://localhost:4222"
    data_plane_use_mock: bool = True
    stripe_api_key: str = ""
    stripe_webhook_secret: str = "whsec_dev_ews_control_plane_test_secret"  # noqa: S105
    portal_base_url: str = "http://localhost:3000/EWS_Portal"

    # AI Platform Gateway (Phase 5)
    ai_provider: Literal["local_grounded", "openai", "azure_openai", "gemini"] = "local_grounded"
    ai_model: str = "gpt-4o-mini"
    ai_api_key: str = ""
    ai_api_base_url: str = ""

    @model_validator(mode="after")
    def _validate_production_guardrails(self) -> Settings:
        if self.app_env == "production":
            if self.auth_allow_dev_tokens:
                raise ValueError("AUTH_ALLOW_DEV_TOKENS must be False in production.")
            if not self.entra_ops_tenant_id or not self.entra_ops_audience:
                raise ValueError("ENTRA_OPS_TENANT_ID and ENTRA_OPS_AUDIENCE are required in prod.")
            if not self.envelope_encryption_key:
                raise ValueError("ENVELOPE_ENCRYPTION_KEY is required in production.")
            if not self.entitlement_signing_private_key_pem:
                raise ValueError("ENTITLEMENT_SIGNING_PRIVATE_KEY_PEM is required in production.")
        return self

    @property
    def resolved_entra_jwks_url(self) -> str:
        if self.entra_ops_jwks_url:
            return self.entra_ops_jwks_url
        if self.entra_ops_tenant_id:
            return (
                f"https://login.microsoftonline.com/{self.entra_ops_tenant_id}/discovery/v2.0/keys"
            )
        return ""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings singleton."""
    return Settings()
