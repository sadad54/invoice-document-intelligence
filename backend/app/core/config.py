from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration, read from environment variables or a .env file."""

    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    # Infrastructure
    database_url: str = "postgresql+psycopg://docintel:docintel@localhost:5432/docintel"
    redis_url: str = "redis://localhost:6379/0"
    # celery: Redis-backed workers (Docker). thread: in-process pool (local dev without Redis).
    # sync: run inline in the caller (tests).
    queue_backend: Literal["celery", "thread", "sync"] = "celery"
    storage_dir: Path = Path("./data/files")

    # API
    api_key: str = ""  # empty disables auth (local dev only)
    max_upload_mb: int = 50
    max_files_per_request: int = 20
    cors_origins: str = "http://localhost:3000"

    # LLM
    llm_provider: Literal["groq", "openai", "anthropic", "mock"] = "groq"
    groq_api_key: str = ""
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_extract_model: str = "openai/gpt-oss-120b"
    groq_classify_model: str = "openai/gpt-oss-20b"
    openai_api_key: str = ""
    openai_extract_model: str = "gpt-4.1-mini"
    openai_classify_model: str = "gpt-4.1-nano"
    anthropic_api_key: str = ""
    anthropic_extract_model: str = "claude-sonnet-5-5"
    anthropic_classify_model: str = "claude-haiku-5-5"
    llm_timeout_s: float = 60.0
    llm_max_retries: int = 3
    llm_max_input_chars: int = 24000

    # Embeddings
    embedding_backend: Literal["fastembed", "hash"] = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    model_cache_dir: Path = Path("./data/models")  # fastembed downloads here (not the system temp drive)

    # Processing
    ocr_dpi: int = 300
    min_text_layer_chars: int = 40  # below this a PDF page is treated as scanned and OCR'd
    page_workers: int = 4
    extract_workers: int = 4
    confidence_threshold: float = 0.6
    amount_tolerance: str = "0.01"
    job_max_attempts: int = 3
    retry_base_delay_s: float = 2.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
