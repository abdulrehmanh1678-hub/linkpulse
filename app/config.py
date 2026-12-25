"""Application settings, read from environment variables or a ``.env`` file."""

from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Each of these is printed in this repository.
PUBLISHED_SALTS = {"dev-only-salt-change-me", "change-me-to-a-long-random-string", "change-me-in-production"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


class Settings(BaseSettings):
    # hide_input_in_errors: a setting that fails its check must not end up in the logs.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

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

    @model_validator(mode="after")
    def _own_salt_in_public(self) -> "Settings":
        """With a known salt, hashing all four billion IPv4 addresses finds any visitor's."""
        if self.ip_hash_salt in PUBLISHED_SALTS and urlsplit(self.base_url).hostname not in LOCAL_HOSTS:
            raise ValueError(
                "IP_HASH_SALT is still an example from the repository, so the stored visitor hashes could be "
                'turned back into addresses. Make your own with: python -c "import secrets; '
                'print(secrets.token_urlsafe(32))"'
            )
        return self

    @property
    def proxies(self) -> int:
        """How many reverse proxies to believe about the visitor's address."""
        return self.proxy_count if self.trust_proxy_headers else 0

    @property
    def public_base(self) -> str:
        return self.base_url.rstrip("/")
