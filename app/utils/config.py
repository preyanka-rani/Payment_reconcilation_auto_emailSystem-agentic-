"""
Configuration management
"""

from pydantic_settings import BaseSettings
from functools import lru_cache
from typing import Optional
import os


class Settings(BaseSettings):
    """Application settings loaded from .env"""

    # pg_service database (172.16.46.174)
    PG_SERVICE_DB_NAME: str = "pg_service"
    PG_SERVICE_DB_HOST: Optional[str] = None
    PG_SERVICE_DB_PORT: Optional[int] = None
    PG_SERVICE_DB_USER: Optional[str] = None
    PG_SERVICE_DB_PASSWORD: Optional[str] = None

    # Cluster 1: Dhaka, Rajshahi, Rangpur, Sylhet (172.16.46.165)
    DIVISIONAL_DB_NAME: str = "mutation_rangpur"  # fallback only
    DIVISIONAL_DB_HOST: Optional[str] = None
    DIVISIONAL_DB_PORT: Optional[int] = None
    DIVISIONAL_DB_USER: Optional[str] = None
    DIVISIONAL_DB_PASSWORD: Optional[str] = None

    # Cluster 2: Barisal, Chottogram, Khulna, Mymensingh (172.16.46.169)
    CLUSTER2_DB_HOST: Optional[str] = None
    CLUSTER2_DB_PORT: Optional[int] = None
    CLUSTER2_DB_USER: Optional[str] = None
    CLUSTER2_DB_PASSWORD: Optional[str] = None

    # Cluster 4 / Court Fee DB: mutationpublic_ext (172.16.49.230)
    COURT_FEE_DB_NAME: str = "mutationpublic_ext"
    COURT_FEE_DB_HOST: Optional[str] = None
    COURT_FEE_DB_PORT: Optional[int] = None
    COURT_FEE_DB_USER: Optional[str] = None
    COURT_FEE_DB_PASSWORD: Optional[str] = None

    # Groq API
    GROQ_API_KEY: str = ""

    # IMAP (Email Ingestion)
    IMAP_SERVER: str = "imap.gmail.com"
    IMAP_PORT: int = 993
    IMAP_EMAIL: str = ""
    IMAP_PASSWORD: str = ""
    IMAP_INBOX: str = "INBOX"
    IMAP_SENT_FOLDER: str = "Sent"

    # SMTP (Email Sending)
    SMTP_SERVER: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_EMAIL: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM_NAME: str = "Payment Verification System"

    # Redis & Celery
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"

    # FastAPI
    API_HOST: str = "0.0.0.0"
    API_PORT: int = 8084
    API_DEBUG: bool = False
    API_WORKERS: int = 4

    # Automation
    PIPELINE_EMAIL_LIMIT: int = 10  # max emails per scheduled run

    # Logging
    LOG_LEVEL: str = "INFO"
    LOG_FILE: str = "logs/payment_reconciliation.log"

    # System
    TIMEZONE: str = "Asia/Kolkata"
    ENVIRONMENT: str = "development"

    class Config:
        env_file = ".env"
        case_sensitive = True


@lru_cache()
def get_settings() -> Settings:
    """Get settings instance (cached)"""
    return Settings()
