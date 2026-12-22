"""Runtime configuration, read from environment variables (see .env.example)."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Pasted secrets often end in a newline; strip it from every string setting.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", str_strip_whitespace=True)

    app_env: str = "dev"  # dev | production
    log_format: str = "json"   # json | text
    log_level: str = "INFO"
    shop_timezone: str = "Asia/Kolkata"

    # Rate limits (see app/security/ratelimit.py). Shared across workers via Postgres.
    rate_limit_enabled: bool = True
    rate_login_per_ip_per_min: int = 20
    rate_login_failures_per_15min: int = 5
    rate_turns_per_user_per_min: int = 30
    rate_ask_per_user_per_min: int = 10
    rate_voice_conn_per_user_per_min: int = 10   # "today" is always the shop's date, whatever the server's clock zone
    database_url: str = "postgresql://janki_app:janki_app_dev@localhost:5432/janki"
    database_owner_url: str = "postgresql://postgres:postgres@localhost:5432/janki"
    janki_app_db_password: str = "janki_app_dev"

    jwt_secret: str = "dev-only-secret-change-me-0123456789abcdef"
    jwt_ttl_minutes: int = 60
    jwt_algorithm: str = "HS256"

    llm_provider: str = "rules"  # rules | openai_compat
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen3:8b"
    llm_api_key: str = "ollama"
    llm_timeout_s: float = 20.0       # total budget per call, retries included
    llm_max_retries: int = 2

    notifier: str = "console"  # console | whatsapp_cloud
    whatsapp_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_api_version: str = "v26.0"
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""

    sheet_sync: bool = True
    sheet_export_path: str = "exports/janki_orders.xlsx"
    google_sheet_key: str = ""
    google_credentials_file: str = ""

    # STT: "local" runs faster-whisper in-process; "openai_compat" calls any OpenAI-compatible
    # /audio/transcriptions endpoint (e.g. Groq's free whisper-large-v3-turbo) for small hosts.
    stt_provider: str = "local"
    stt_base_url: str = "https://api.groq.com/openai/v1"
    stt_api_key: str = ""
    stt_model: str = "whisper-large-v3-turbo"
    stt_timeout_s: float = 20.0
    whisper_model: str = "small"
    whisper_compute_type: str = "int8"
    preload_stt: bool = False   # load Whisper at startup (deployments), not on the first voice note
    tts_voice: str = "hi-IN-SwaraNeural"

    nl2sql_max_rows: int = 200
    nl2sql_timeout_ms: int = 3000


@lru_cache
def get_settings() -> Settings:
    return Settings()
