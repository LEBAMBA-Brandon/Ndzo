from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_secret: str
    token_ttl_seconds: int = 300
    session_rate_per_minute: int = 10
    max_sessions_per_ip: int = 2
    max_total_sessions: int = 50
    max_session_seconds: int = 1800
    idle_timeout_seconds: int = 30
    max_chunk_bytes: int = 16000

    model_config = SettingsConfigDict(env_file=".env")


settings = Settings()
