"""Application configuration loaded from environment variables."""

import os
from dataclasses import dataclass
from pathlib import Path


def _clean_admin_path(raw: str) -> str:
    cleaned = (raw or "admin").strip().strip("/")
    if not cleaned or "/" in cleaned:
        return "admin"
    return cleaned


@dataclass(frozen=True)
class Settings:
    azure_speech_endpoint: str
    azure_speech_key: str
    azure_speech_api_version: str
    mai_model: str
    admin_path: str
    admin_username: str
    admin_password: str
    secret_key: str
    db_path: Path
    temp_dir: Path
    default_monthly_quota_minutes: int
    retention_days: int
    max_upload_mb: int
    session_ttl_hours: int
    remember_days: int
    footer_text: str


def get_settings() -> Settings:
    return Settings(
        azure_speech_endpoint=os.getenv("AZURE_SPEECH_ENDPOINT", "").rstrip("/"),
        azure_speech_key=os.getenv("AZURE_SPEECH_KEY", ""),
        azure_speech_api_version=os.getenv("AZURE_SPEECH_API_VERSION", "2025-10-15"),
        mai_model=os.getenv("MAI_MODEL", "MAI-Transcribe-2.5"),
        admin_path=_clean_admin_path(os.getenv("ADMIN_PATH", "admin")),
        admin_username=os.getenv("ADMIN_USERNAME", "admin"),
        admin_password=os.getenv("ADMIN_PASSWORD", "admin123456"),
        secret_key=os.getenv("SECRET_KEY", "dev-insecure-secret-change-in-production"),
        db_path=Path(os.getenv("DB_PATH", "./data/app.db")),
        temp_dir=Path(os.getenv("TEMP_DIR", "./data/tmp")),
        default_monthly_quota_minutes=int(os.getenv("DEFAULT_MONTHLY_QUOTA_MINUTES", "60")),
        retention_days=int(os.getenv("RETENTION_DAYS", "180")),
        max_upload_mb=int(os.getenv("MAX_UPLOAD_MB", "500")),
        session_ttl_hours=int(os.getenv("SESSION_TTL_HOURS", "168")),
        remember_days=int(os.getenv("REMEMBER_DAYS", "90")),
        footer_text=os.getenv("FOOTER_TEXT", "").strip(),
    )
