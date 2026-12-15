import secrets
import warnings

from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_DEFAULT = "change-me-to-a-random-string"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    secret_key: str = _INSECURE_DEFAULT
    database_url: str = "sqlite:///./finetune.db"
    upload_dir: str = "./uploads"
    models_dir: str = "./models"
    clips_dir: str = "../out"
    hf_token: str = ""
    access_token_expire_minutes: int = 480  # 8 hours
    max_upload_bytes: int = 50 * 1024 * 1024  # 50 MB
    allowed_origins: str = ""  # comma-separated; empty = same-origin only
    admin_username: str = "admin"
    admin_password_hash: str = ""
    demo_mode: bool = True


settings = Settings()

if settings.secret_key == _INSECURE_DEFAULT:
    settings.secret_key = secrets.token_urlsafe(64)
    warnings.warn(
        "SECRET_KEY not set — using a random ephemeral key. "
        "Set SECRET_KEY in .env for persistent sessions.",
        stacklevel=1,
    )
