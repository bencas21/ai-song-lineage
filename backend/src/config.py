from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://music:music@localhost:5433/music_lineage"
    anthropic_api_key: str = ""
    google_api_key: str = ""
    youtube_api_key: str = ""
    max_cost_per_submission_usd: float = 3.00


settings = Settings()
