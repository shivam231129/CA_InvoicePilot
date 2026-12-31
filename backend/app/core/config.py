from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    """Settings come from environment variables or the .env file in the project root."""

    model_config = SettingsConfigDict(env_file=ROOT_DIR / ".env", extra="ignore")

    database_url: SecretStr
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Sign-in
    allow_registration: bool = True
    session_hours: int = 12
    cookie_secure: bool = False  # set to true when served over HTTPS

    # Email, for "forgot password". Gmail needs an app password, not the normal one.
    email_address: str = ""
    email_app_password: SecretStr = SecretStr("")
    email_host: str = "smtp.gmail.com"
    app_url: str = "http://localhost:5173"  # where people open the site; used in the link

    # Uploads
    storage_dir: Path = ROOT_DIR / "storage"
    max_file_mb: int = 20
    max_pdf_mb: int = 100  # a scanned bundle of bills is much larger than one bill
    max_files_per_upload: int = 50
    max_pages: int = 100

    # Extraction. auto = Claude when a key is set in .env, otherwise the offline reader.
    extraction_engine: Literal["auto", "claude", "local"] = "auto"
    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-haiku-5-5"
    # A second model that reads a document again when the first reading fails the checks. Empty = off.
    anthropic_backup_model: str = ""
    # OCR always runs first, on this computer. Below the threshold, Claude Vision reads the document.
    ocr_engine: Literal["PaddleOCR"] = "PaddleOCR"
    ocr_quality_threshold: float = Field(0.9, ge=0, le=1)
    ocr_min_confidence: float = Field(0.9, ge=0, le=1)  # a line read with less counts as unclear
    ocr_min_characters: int = Field(40, ge=1)  # a page with less text counts as not read
    worker_threads: int = 2

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def email_ready(self) -> bool:
        return bool(self.email_address.strip() and self.email_app_password.get_secret_value().strip())

    @property
    def engine(self) -> str:
        if self.extraction_engine != "auto":
            return self.extraction_engine
        has_key = self.anthropic_api_key and self.anthropic_api_key.get_secret_value().strip()
        return "claude" if has_key else "local"


@lru_cache
def get_settings() -> Settings:
    return Settings()
