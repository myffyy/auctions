from decimal import Decimal
from functools import cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки приложения, получаемые из переменных окружения."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://auctions:auctions@localhost:5432/auctions"
    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    metrics_port: int | None = Field(default=None, ge=1, le=65535)
    readiness_probe_interval: float = Field(default=15.0, ge=0, le=3600)
    commission_rate: Decimal = Field(default=Decimal("10.00"), ge=0, le=100)
    session_secret: str = "change-me-before-production"
    admin_last_name: str = "Попрядухин"
    admin_first_name: str = "Евгений"
    admin_middle_name: str = "Романович"
    admin_username: str = "myffy"
    admin_password: str = "abcd1234!"


@cache
def get_settings() -> Settings:
    """Вернуть единый объект настроек приложения."""

    return Settings()
