"""Настройки приложения. Секреты читаются только из окружения и backend/.env."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "INFO"
    tz: str = "Europe/Moscow"
    database_url: str = "sqlite:///./data/app.db"
    log_jsonl_path: str = "logs/app.jsonl"
    port: int = 18080

    daily_post_hour: int = 10
    daily_post_minute: int = 0
    comments_interval_minutes: int = 30
    weekly_dashboard_day: str = "mon"
    weekly_dashboard_hour: int = 9
    weekly_dashboard_minute: int = 0

    # Единый адрес: https://api.proxyapi.ru/v1
    # Ключ читается из PROXYAPI_KEY. Если он пуст — из прежнего PROXYAPI_API_KEY.
    proxyapi_base_url: str = "https://api.proxyapi.ru/v1"
    proxyapi_key: str = ""
    proxyapi_api_key: str = ""
    image_model: str = ""

    vk_token: str = ""
    vk_community_token: str = ""
    vk_user_token: str = ""
    vk_group_id: str = ""

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    verification_timeout_hours: int = 12


settings = Settings()
