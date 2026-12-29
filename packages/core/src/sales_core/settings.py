from pathlib import Path

from pydantic import Field, PostgresDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: PostgresDsn = PostgresDsn(
        "postgresql+psycopg://sales:sales@localhost:54329/sales"
    )
    app_version: str = "dev"
    tenant_id: str = "aurora"
    deepinfra_api_key: SecretStr | None = None
    embedding_model: str = "BAAI/bge-m3"
    rerank_model: str = "Qwen/Qwen3-Reranker-4B"
    chat_model: str = "deepseek-ai/DeepSeek-V4.1-Flash"
    kb_dir: Path = Path("kb")
    evals_dir: Path = Path("evals")
    langsmith_api_key: SecretStr | None = None
    langsmith_endpoint: str = "https://aws.api.smith.langchain.com"
    langsmith_project: str = "sales-agent-dev"
    review_queue_name: str = "待審核"
    error_queue_name: str = "執行錯誤"
    review_extends_trace_retention: bool = True
    judge_model: str = "Qwen/Qwen4-Max"
    drafting_model: str = "Qwen/Qwen4-Max"
    github_token: SecretStr | None = None
    github_repository: str = "weiii576/sales-agent-with-o11y"
    github_base_branch: str = "main"
    loop_runs_regression_gates: bool = True
    approval_runs_retrieval_check: bool = True
    judge_sample_rate: float = Field(default=1.0, ge=0, le=1)
    judge_agreement_threshold: float = Field(default=0.9, ge=0, le=1)
    user_id_salt: SecretStr = SecretStr("local-development")
    rephrase_similarity_threshold: float = Field(default=0.87, ge=0, le=1)
    chat_requests_per_minute: int = Field(default=20, ge=1)
    admin_service_token: SecretStr | None = Field(default=None, min_length=32)
    trusted_proxies: str = ""

    @field_validator(
        "deepinfra_api_key",
        "langsmith_api_key",
        "github_token",
        "admin_service_token",
        mode="before",
    )
    @classmethod
    def _empty_key_is_missing(cls, value: object) -> object:
        return None if value == "" else value
