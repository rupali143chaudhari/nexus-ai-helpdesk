import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


class Settings:
    PROJECT_NAME: str = "NexusAI Multi-Tenant Helpdesk & RAG Platform"
    VERSION: str = "1.0.0"
    DATABASE_URL: str = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'nexus_helpdesk.db'}")
    REDIS_URL: str = os.getenv("REDIS_URL", "")
    JWT_SECRET_KEY: str = os.getenv("JWT_SECRET_KEY", "nexus-ai-mca-final-year-secret-2026")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "180"))
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "").strip()
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    RAG_CONFIDENCE_THRESHOLD: float = float(os.getenv("RAG_CONFIDENCE_THRESHOLD", "0.22"))
    EMBEDDING_DIM: int = 256


settings = Settings()
