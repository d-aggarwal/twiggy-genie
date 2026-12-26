"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Required application settings.

    Values are loaded from process environment variables only. In particular,
    no local ``.env`` file is configured or read here.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str
    llm_api_key: SecretStr
    llm_base_url: str
    llm_model: str
    mcp_endpoint: str | None = None
    mcp_allowed_hosts: list[str] = ["localhost:*", "127.0.0.1:*", "[::1]:*"]
    mcp_allowed_origins: list[str] = ["http://localhost:6274"]


@lru_cache
def get_settings() -> Settings:
    """Return cached settings after validating required environment values."""

    return Settings()


def validate_settings() -> Settings:
    """Validate startup configuration without exposing secret values.

    Pydantic's validation details contain field names and safe error messages,
    but this function deliberately emits only the names of missing settings.
    """

    try:
        return get_settings()
    except ValidationError as exc:
        missing = [
            str(error["loc"][-1]).upper()
            for error in exc.errors()
            if error["type"] == "missing"
        ]
        if missing:
            names = ", ".join(sorted(set(missing)))
            raise RuntimeError(
                f"Missing required environment setting(s): {names}. "
                "Set them before starting the application."
            ) from None
        raise RuntimeError(
            "Invalid application configuration. Check the required "
            "environment settings."
        ) from None
