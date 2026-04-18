from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings


CURRENT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = CURRENT_DIR.parent
PROJECT_DIR = BACKEND_DIR.parent
DEFAULT_SQLITE_PATH = str(BACKEND_DIR / "data" / "warehouse.db")

# Load env in order: backend/.env -> project/.env
load_dotenv(BACKEND_DIR / ".env", override=False)
load_dotenv(PROJECT_DIR / ".env", override=False)


class Settings(BaseSettings):
    app_name: str = "AI Data Analyst Agent"
    app_version: str = "0.1.0"
    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    sqlite_path: str = DEFAULT_SQLITE_PATH
    database_url: str = Field(default="", validation_alias=AliasChoices("DATABASE_URL", "DB_URI"))
    max_rows: int = 200
    default_limit: int = 100
    default_dataset_id: str = Field(
        default="",
        validation_alias=AliasChoices("DEFAULT_DATASET_ID"),
    )
    datasets_config_path: str = Field(
        default="",
        validation_alias=AliasChoices("DATASETS_CONFIG_PATH"),
    )
    max_repair_attempts: int = 3
    llm_provider: str = "openai"
    llm_base_url: str = Field(
        default="https://api.openai.com/v1",
        validation_alias=AliasChoices("LLM_BASE_URL", "OPENAI_BASE_URL"),
    )
    llm_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("LLM_API_KEY", "OPENAI_API_KEY"),
    )
    llm_model_id: str = Field(
        default="gpt-4o-mini",
        validation_alias=AliasChoices("LLM_MODEL_ID", "MODEL_NAME"),
    )
    llm_temperature: float = 0.0
    llm_max_tokens: int = 800
    llm_timeout_seconds: int = 60
    sql_generation_model_ids: str = Field(
        default="",
        validation_alias=AliasChoices("SQL_GENERATION_MODEL_IDS"),
    )
    next_question_llm_base_url: str = Field(
        default="",
        validation_alias=AliasChoices("NEXT_QUESTION_LLM_BASE_URL"),
    )
    next_question_llm_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("NEXT_QUESTION_LLM_API_KEY"),
    )
    next_question_llm_model_id: str = Field(
        default="",
        validation_alias=AliasChoices("NEXT_QUESTION_LLM_MODEL_ID"),
    )
    next_question_llm_temperature: float = Field(
        default=0.2,
        validation_alias=AliasChoices("NEXT_QUESTION_LLM_TEMPERATURE"),
    )
    next_question_llm_max_tokens: int = Field(
        default=1024,
        validation_alias=AliasChoices("NEXT_QUESTION_LLM_MAX_TOKENS"),
    )
    next_question_llm_timeout_seconds: int = Field(
        default=30,
        validation_alias=AliasChoices("NEXT_QUESTION_LLM_TIMEOUT_SECONDS"),
    )
    report_llm_base_url: str = Field(
        default="",
        validation_alias=AliasChoices("REPORT_LLM_BASE_URL"),
    )
    report_llm_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("REPORT_LLM_API_KEY"),
    )
    report_llm_model_id: str = Field(
        default="",
        validation_alias=AliasChoices("REPORT_LLM_MODEL_ID"),
    )
    report_llm_temperature: float = Field(
        default=0.2,
        validation_alias=AliasChoices("REPORT_LLM_TEMPERATURE"),
    )
    report_llm_max_tokens: int = Field(
        default=2048,
        validation_alias=AliasChoices("REPORT_LLM_MAX_TOKENS"),
    )
    report_llm_timeout_seconds: int = Field(
        default=60,
        validation_alias=AliasChoices("REPORT_LLM_TIMEOUT_SECONDS"),
    )
    langsmith_tracing: bool = Field(
        default=False,
        validation_alias=AliasChoices("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"),
    )
    langsmith_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("LANGSMITH_API_KEY", "LANGCHAIN_API_KEY"),
    )
    langsmith_endpoint: str = Field(
        default="https://api.smith.langchain.com",
        validation_alias=AliasChoices("LANGSMITH_ENDPOINT", "LANGCHAIN_ENDPOINT"),
    )
    langsmith_project: str = Field(
        default="ai-data-analyst-agent",
        validation_alias=AliasChoices("LANGSMITH_PROJECT", "LANGCHAIN_PROJECT"),
    )
    langsmith_project_url: str = Field(
        default="",
        validation_alias=AliasChoices("LANGSMITH_PROJECT_URL"),
    )

    class Config:
        env_file = ".env"
        case_sensitive = False
        extra = "ignore"

    def cors_origins_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key and self.llm_model_id)

    def sql_generation_model_ids_list(self) -> list[str]:
        raw = (self.sql_generation_model_ids or "").strip()
        candidates = [item.strip() for item in raw.split(",")] if raw else [self.llm_model_id]
        seen: set[str] = set()
        model_ids: list[str] = []
        for model_id in candidates:
            if not model_id or model_id in seen:
                continue
            seen.add(model_id)
            model_ids.append(model_id)
        if not model_ids and self.llm_model_id:
            model_ids = [self.llm_model_id]
        return model_ids

    def next_question_llm_enabled(self) -> bool:
        return bool(self.next_question_llm_api_key and self.next_question_llm_model_id)

    def report_llm_enabled(self) -> bool:
        return bool(self.report_llm_api_key and self.report_llm_model_id)

    def model_post_init(self, __context) -> None:
        semantic_dir = BACKEND_DIR / "app" / "semantic"
        if not self.sqlite_path or not str(self.sqlite_path).strip():
            self.sqlite_path = DEFAULT_SQLITE_PATH
        if not self.database_url:
            sqlite_posix = Path(self.sqlite_path).resolve().as_posix()
            self.database_url = f"sqlite:///{sqlite_posix}"
        if not self.next_question_llm_base_url:
            self.next_question_llm_base_url = self.llm_base_url
        if not self.next_question_llm_api_key:
            self.next_question_llm_api_key = self.llm_api_key
        if not self.next_question_llm_model_id:
            self.next_question_llm_model_id = self.llm_model_id
        if not self.report_llm_base_url:
            self.report_llm_base_url = self.llm_base_url
        if not self.report_llm_api_key:
            self.report_llm_api_key = self.llm_api_key
        if not self.report_llm_model_id:
            self.report_llm_model_id = self.llm_model_id
        if not self.report_llm_max_tokens:
            self.report_llm_max_tokens = self.llm_max_tokens
        if not self.report_llm_timeout_seconds:
            self.report_llm_timeout_seconds = self.llm_timeout_seconds
        if not self.sql_generation_model_ids:
            self.sql_generation_model_ids = self.llm_model_id
        if not self.datasets_config_path:
            self.datasets_config_path = str((semantic_dir / "datasets.json").resolve())


settings = Settings()
