from pathlib import Path

from pydantic import PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: PostgresDsn = PostgresDsn(
        "postgresql+psycopg://sales:sales@localhost:54329/sales"
    )
    app_version: str = "dev"
    deepinfra_api_key: SecretStr | None = None
    embedding_model: str = "BAAI/bge-m3"
    kb_dir: Path = Path("kb")
