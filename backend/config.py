import secrets
import warnings

from pydantic_settings import BaseSettings, SettingsConfigDict

_INSECURE_DEFAULT = "change-me-to-a-random-string"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    secret_key: str = _INSECURE_DEFAULT
    clips_dir: str = "../out"
    access_token_expire_minutes: int = 480  # 8 hours
    max_upload_bytes: int = 50 * 1024 * 1024  # 50 MB
    max_video_bytes: int = 4 * 10**9  # a video sent from the app
    allowed_origins: str = ""  # comma-separated; empty = same-origin only
    admin_username: str = "admin"
    admin_password_hash: str = ""
    demo_mode: bool = True
    # On an online server: the app is reachable from the internet and keeps the schedule.
    server_mode: bool = False


settings = Settings()

if settings.server_mode and (
    settings.demo_mode or not settings.admin_password_hash or settings.secret_key == _INSECURE_DEFAULT
):
    raise SystemExit(
        "SERVER_MODE needs DEMO_MODE=false, ADMIN_PASSWORD_HASH and SECRET_KEY: "
        "without them anybody on the internet could get in."
    )

if settings.secret_key == _INSECURE_DEFAULT:
    settings.secret_key = secrets.token_urlsafe(64)
    warnings.warn(
        "SECRET_KEY not set — using a random ephemeral key. "
        "Set SECRET_KEY in .env for persistent sessions.",
        stacklevel=1,
    )
