"""Application settings, read from environment variables or a ``.env`` file."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./linkpulse.db"
    base_url: str = "http://localhost:8000"
    ip_hash_salt: str = "dev-only-salt-change-me"

    rate_limit_api_per_minute: int = Field(60, ge=1)
    rate_limit_redirect_per_minute: int = Field(300, ge=1)

    code_length: int = Field(7, ge=4, le=16)
    max_url_length: int = Field(2048, ge=64)
    trust_proxy_headers: bool = False
    proxy_count: int = Field(1, ge=1, le=10)

    bootstrap_api_key: str | None = None

    @property
    def proxies(self) -> int:
        """How many reverse proxies to believe about the visitor's address."""
        return self.proxy_count if self.trust_proxy_headers else 0

    @property
    def public_base(self) -> str:
        return self.base_url.rstrip("/")
