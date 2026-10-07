from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    app_name: str = "healthbridge"
    environment: str = "development"
    mongo_uri: str = "mongodb://mongo:27017"
    mongo_database: str = "healthbridge"
    auth_disabled: bool = False
    oidc_discovery_url: str = (
        "http://keycloak:8080/realms/healthbridge/.well-known/openid-configuration"
    )
    jwt_issuer: str = "http://keycloak:8080/realms/healthbridge"
    jwt_audience: str = "healthbridge-api"
    jwks_cache_seconds: int = 300
    kafka_enabled: bool = False
    kafka_bootstrap_servers: str = "redpanda:9092"
    kafka_raw_topic: str = "ingest.fhir.raw"
    kafka_dead_letter_topic: str = "ingest.fhir.dlq"
    kafka_consumer_group: str = "healthbridge-normalizer"
    hapi_fhir_base_url: str = "https://hapi.fhir.org/baseR4"
    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str = "otel-collector:4317"
    dashboard_allowed_origins: str = "http://localhost:5173"
    mcp_write_enabled: bool = False
    mailhog_api_url: str = "http://mailhog:8025/api/v2/messages"
    mailhog_poll_seconds: float = 5.0
    mailhog_smtp_host: str = "mailhog"
    mailhog_smtp_port: int = 1025
    demo_controls_enabled: bool = False
    demo_control_key: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
