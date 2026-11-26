from decimal import Decimal
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR.parent / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Autonomous 3-Way AP Reconciliation Bot"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    demo_mock_ai: bool = True
    database_url: str = f"sqlite:///{BASE_DIR / 'reconcile_bot.db'}"
    upload_dir: Path = BASE_DIR / "storage" / "uploads"
    generated_dir: Path = BASE_DIR / "storage" / "generated"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Optional Live Omnichannel Comms Settings
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_pass: str = ""
    smtp_from: str = ""
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    imap_user: str = ""
    imap_pass: str = ""
    imap_poll_interval_sec: int = 10
    slack_webhook_url: str = ""
    sandbox_recipient_email: str = ""
    auto_send_dispute_threshold_dec: Decimal = Decimal("500.00")
    app_public_url: str = "http://localhost:3000"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
settings.upload_dir.mkdir(parents=True, exist_ok=True)
settings.generated_dir.mkdir(parents=True, exist_ok=True)
