"""
Celery configuration for async email processing
"""

from celery import Celery
from celery.schedules import crontab
from app.utils.config import get_settings
import logging

logger = logging.getLogger(__name__)

settings = get_settings()

# Initialize Celery
celery_app = Celery("payment_reconciliation")

# Configure Celery
celery_app.conf.update(
    broker_url=settings.CELERY_BROKER_URL,
    result_backend=settings.CELERY_RESULT_BACKEND,
    include=["app.services.tasks"],
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=30 * 60,  # 30 minutes hard limit
    task_soft_time_limit=25 * 60,  # 25 minutes soft limit
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=1000,
)

# Periodic task schedule (Celery Beat)
celery_app.conf.beat_schedule = {
    # TODO: change back to crontab(minute="*/30") after testing
    "auto-full-pipeline-every-30-min": {
        "task": "tasks.auto_full_pipeline",
        "schedule": crontab(minute="*/30"),  # every 30 minutes
    },
}

logger.info("Celery configured successfully")
