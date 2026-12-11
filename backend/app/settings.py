from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=Path(__file__).resolve().parents[2] / '.env', extra='ignore')
    database_url: str = 'postgresql+psycopg://fishes_app:password@127.0.0.1:5432/fishes'
    data_dir: Path = Path(__file__).resolve().parents[2] / 'data'
    telegram_bot_token: str = ''
    telegram_bot_username: str = ''
    app_base_url: str = 'http://localhost:5173'


settings = Settings()

