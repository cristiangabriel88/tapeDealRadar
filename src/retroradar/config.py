"""Application configuration, loaded from environment variables (prefix RETRORADAR_) or a .env file.

Secrets are never hardcoded: the session key and password hash must come from the environment.
User-editable business settings (fees, thresholds, digest options) live in the database, not here.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RETRORADAR_", env_file=".env", extra="ignore")

    data_dir: Path = Path("./var")
    secret_key: SecretStr = SecretStr("")
    password_hash: SecretStr = SecretStr("")
    # False = no login page. Only allowed while the server listens on loopback (see problems()).
    auth: bool = True
    host: str = "127.0.0.1"
    port: int = 8080
    demo: bool = False
    log_level: str = "INFO"

    @property
    def db_path(self) -> Path:
        # Demo data is kept in a physically separate database so it can never mix with real listings.
        return self.data_dir / ("demo.db" if self.demo else "retroradar.db")

    @property
    def db_url(self) -> str:
        return f"sqlite:///{self.db_path.as_posix()}"

    @property
    def is_loopback(self) -> bool:
        return self.host in ("127.0.0.1", "localhost", "::1")

    @property
    def auth_disabled_unsafely(self) -> bool:
        # Without a login the interface must never be reachable from the network.
        return not self.auth and not self.is_loopback

    def problems(self) -> list[str]:
        """Configuration errors that prevent safe operation, reported at startup."""
        issues = []
        if len(self.secret_key.get_secret_value()) < 32:
            issues.append("RETRORADAR_SECRET_KEY is missing or shorter than 32 characters.")
        if self.auth and not self.password_hash.get_secret_value().startswith("$argon2"):
            issues.append("RETRORADAR_PASSWORD_HASH is missing; run `retroradar hash-password`.")
        if self.auth_disabled_unsafely:
            issues.append("RETRORADAR_AUTH=0 requires RETRORADAR_HOST=127.0.0.1 (no network access without login).")
        return issues


@lru_cache
def get_settings() -> Settings:
    return Settings()
