"""Application settings loaded from config.yaml and OSINT_* environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, Field
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]


class ProviderPolicy(BaseModel):
    """Per-provider toggle loaded from config.yaml."""

    enabled: bool = True


class RateLimitConfig(BaseModel):
    """Token-bucket / concurrency budget for a single provider."""

    requests_per_second: float = 1.0
    max_concurrent: int = 1


class TierPolicy(BaseModel):
    enabled: bool = True


class ConcurrencyConfig(BaseModel):
    max_providers: int = 8
    default_per_provider: int = 2
    account_enum_global: int = 5
    account_enum_per_host: int = 2
    per_provider: dict[str, int] = Field(default_factory=dict)


class TimeoutConfig(BaseModel):
    default: float = 8.0
    smtp_step: float = 8.0
    smtp_greylist_retry_seconds: int = 90
    playwright: float = 20.0
    dork: float = 10.0


class BudgetConfig(BaseModel):
    max_cost_units_per_run: float = 20.0
    hard_stop: bool = True


class ExpansionConfig(BaseModel):
    min_confidence: int = Field(default=80, ge=0, le=100)
    max_depth: int = 2
    max_children: int = 10


class ProxyConfig(BaseModel):
    enabled: bool = False
    url: str = "socks5://127.0.0.1:9050"
    providers: list[str] = Field(default_factory=list)


class PresetConfig(BaseModel):
    """Provider preset mapping to tier caps and optional provider overrides."""

    tiers: list[str] = Field(default_factory=list)
    disabled_providers: list[str] = Field(default_factory=list)
    enabled_providers: list[str] = Field(default_factory=list)


class BreakerConfig(BaseModel):
    failure_threshold: int = 5
    open_seconds: int = 1800
    min_calls_for_quarantine: int = 20
    quarantine_success_rate: float = 0.40


class Settings(BaseSettings):
    """Runtime configuration; env vars override config.yaml."""

    host: str = "127.0.0.1"
    port: int = 8000
    sqlite_path: str = "./data/cache.db"
    log_path: str = "./data/app.log"
    raw_dir: str = "./data/raw"
    raw_retention_days: int = 90
    reveal_secrets: bool = False
    http_timeout: float = 8.0
    confidence_threshold: int = Field(default=80, ge=0, le=100)

    api_key_enabled: bool = False
    api_key: str | None = None

    # Provider API keys (missing key = provider auto-disabled with a log line)
    numverify_key: str | None = None
    veriphone_key: str | None = None
    emailrep_key: str | None = None
    hibp_key: str | None = None
    hlr_key: str | None = None
    github_token: str | None = None
    hunter_key: str | None = None
    abstract_key: str | None = None
    dehashed_key: str | None = None
    snusbase_key: str | None = None
    leakcheck_key: str | None = None
    breachdirectory_key: str | None = None
    telegram_session: str | None = None
    telegram_api_id: int | None = None
    telegram_api_hash: str | None = None
    signal_account: str | None = None

    tiers: dict[str, TierPolicy] = Field(default_factory=dict)
    concurrency: ConcurrencyConfig = Field(default_factory=ConcurrencyConfig)
    timeouts: TimeoutConfig = Field(default_factory=TimeoutConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    expansion: ExpansionConfig = Field(default_factory=ExpansionConfig)
    proxy: ProxyConfig = Field(default_factory=ProxyConfig)
    presets: dict[str, PresetConfig] = Field(default_factory=dict)
    notifications: dict[str, Any] = Field(default_factory=dict)
    scheduler_poll_seconds: float = 10.0
    scheduler_base_url: str = "http://127.0.0.1:8000"
    auth_enabled: bool = False
    auth_token_hash: str | None = None
    auth_token_file: str = "./data/auth_token"
    auth_rate_limit_per_minute: int = 10
    encrypt_raw: bool = True
    encryption_key_path: str = "./data/encryption.key"
    age_identity_path: str = "./data/age.key"
    breaker: BreakerConfig = Field(default_factory=BreakerConfig)
    half_lives: dict[str, float] = Field(
        default_factory=lambda: {
            "identity": 180.0,
            "presence": 7.0,
            "breach": 365.0,
            "social": 30.0,
        }
    )
    reliability: dict[str, float] = Field(default_factory=dict)

    ttl_days: dict[str, float] = Field(
        default_factory=lambda: {
            "free": 7.0,
            "free_tier": 1.0,
            "paid": 7.0,
            "experimental": 30.0,
        }
    )
    rate_limits: dict[str, RateLimitConfig] = Field(default_factory=dict)
    provider_defaults: dict[str, ProviderPolicy] = Field(default_factory=dict)

    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(
        env_prefix="OSINT_",
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        yaml_file=str(PROJECT_ROOT / "config.yaml"),
        yaml_file_encoding="utf-8",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        return (
            init_settings,
            env_settings,
            YamlConfigSettingsSource(settings_cls),
            dotenv_settings,
            file_secret_settings,
        )

    def resolve_path(self, raw: str) -> Path:
        """Resolve a configured path relative to the project root unless absolute."""
        path = Path(raw)
        return path if path.is_absolute() else PROJECT_ROOT / path

    def key_for_env(self, env_name: str | None) -> str | None:
        """Look up a provider API key by its environment variable name."""
        if not env_name:
            return None
        value: Any = getattr(self, env_name.lower(), None)
        return value if isinstance(value, str) and value.strip() else None

    def prior_for(self, provider: str, default: float = 0.6) -> float:
        """Return the configured reliability prior for a provider."""
        return float(self.reliability.get(provider, default))

    def timeout_for(self, kind: str = "default") -> float:
        """Return a configured timeout in seconds."""
        return float(getattr(self.timeouts, kind, self.timeouts.default))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached Settings instance (clear cache in tests via get_settings.cache_clear())."""
    return Settings()
