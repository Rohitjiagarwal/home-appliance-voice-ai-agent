"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")


def default_service_date() -> str:
    configured = os.getenv("SERVICE_DATE", "").strip()
    if configured:
        return configured
    return (date.today() + timedelta(days=1)).isoformat()


@dataclass(frozen=True)
class Settings:
    llm_provider: str = os.getenv("LLM_PROVIDER", "mock").strip().lower()
    ollama_model: str = os.getenv("OLLAMA_MODEL", "qwen2.5:3b").strip()
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip()
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "").strip()
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip()
    google_api_key: str = os.getenv("GOOGLE_API_KEY", "").strip()
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

    db_backend: str = os.getenv("DB_BACKEND", "memory").strip().lower()
    postgres_dsn: str = os.getenv(
        "POSTGRES_DSN",
        "postgresql://voiceagent:voiceagent_dev@localhost:5432/repair_service",
    ).strip()
    mongodb_uri: str = os.getenv(
        "MONGODB_URI",
        "mongodb://voiceagent:voiceagent_dev@localhost:27018/repair_service?authSource=admin",
    ).strip()
    mongodb_db: str = os.getenv("MONGODB_DB", "repair_service").strip()

    service_date: str = default_service_date()
    rag_min_score: float = float(os.getenv("RAG_MIN_SCORE", "0.18"))
    max_dtmf_retries: int = int(os.getenv("MAX_DTMF_RETRIES", "2"))

    langsmith_project: str = os.getenv("LANGSMITH_PROJECT", "voice-ai-repair-agent").strip()
    langsmith_enabled: bool = (
        os.getenv("LANGCHAIN_TRACING_V2", "").lower() == "true"
        or os.getenv("LANGSMITH_TRACING", "").lower() == "true"
    )

    seed_data_path: Path = PROJECT_ROOT / "data" / "seed" / "seed_data.json"
    simulated_calls_path: Path = PROJECT_ROOT / "data" / "seed" / "simulated_batch_calls.json"
    knowledge_base_dir: Path = PROJECT_ROOT / "data" / "knowledge_base"
    jsonl_path: Path = PROJECT_ROOT / "data" / "fine_tuning" / "detail_extraction_samples.jsonl"
    outputs_dir: Path = PROJECT_ROOT / "outputs"


def get_settings() -> Settings:
    return Settings()
