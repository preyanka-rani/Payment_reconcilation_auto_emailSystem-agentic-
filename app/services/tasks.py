"""
Celery tasks for async processing
"""

from app.services.celery_app import celery_app
from app.workflows.orchestration import run_workflow_sync
from app.services.email_ingest import EmailIngestService
import logging
from typing import Dict

logger = logging.getLogger(__name__)


@celery_app.task(
    bind=True, max_retries=3, default_retry_delay=60, name="tasks.process_email"
)
def process_email_task(self, email_data: Dict):
    """
    Process a single email through reconciliation workflow

    Args:
        email_data: Email data dictionary

    Returns:
        Processing result
    """
    try:
        logger.info(f"Processing email task: {email_data.get('subject', 'No subject')}")

        # Run workflow
        final_state = run_workflow_sync(email_data)

        result = {
            "success": True,
            "decision": final_state.decision,
            "logs": final_state.logs,
            "errors": final_state.errors,
            "log_id": final_state.log_id,
            "feedback_sent": final_state.feedback_sent,
        }

        logger.info(f"Email processed successfully: {result}")
        return result

    except Exception as exc:
        logger.error(f"Error processing email: {exc}")
        # Retry with exponential backoff
        raise self.retry(exc=exc, countdown=2**self.request.retries)


@celery_app.task(
    bind=True, default_retry_delay=30, name="tasks.fetch_and_process_emails"
)
def fetch_and_process_emails_task(self, limit: int = 10):
    """
    Fetch unread emails and push to processing queue

    Args:
        limit: Maximum emails to fetch

    Returns:
        Processing summary
    """
    try:
        logger.info(f"Fetching emails (limit: {limit})")

        # Initialize email service
        email_service = EmailIngestService()

        # Fetch unread emails
        emails = email_service.fetch_unread_emails(limit=limit)

        logger.info(f"Fetched {len(emails)} emails")

        # Queue each email for processing
        task_ids = []
        for email_data in emails:
            task = process_email_task.delay(email_data)
            task_ids.append(task.id)
            logger.info(
                f"Queued email: {email_data.get('subject', 'No subject')} (Task ID: {task.id})"
            )

        return {
            "fetched_count": len(emails),
            "queued_count": len(task_ids),
            "task_ids": task_ids,
        }

    except Exception as exc:
        logger.error(f"Error fetching emails: {exc}")
        raise self.retry(exc=exc)


@celery_app.task(bind=True, default_retry_delay=30, name="tasks.fetch_recent_emails")
def fetch_recent_emails_task(self, hours: int = 1):
    """
    Fetch emails from last N hours

    Args:
        hours: Hours to look back

    Returns:
        Processing summary
    """
    try:
        logger.info(f"Fetching emails from last {hours} hours")

        email_service = EmailIngestService()
        emails = email_service.fetch_emails_since(hours=hours)

        logger.info(f"Fetched {len(emails)} recent emails")

        # Queue for processing
        task_ids = []
        for email_data in emails:
            task = process_email_task.delay(email_data)
            task_ids.append(task.id)

        return {
            "fetched_count": len(emails),
            "queued_count": len(task_ids),
            "task_ids": task_ids,
        }

    except Exception as exc:
        logger.error(f"Error fetching recent emails: {exc}")
        raise self.retry(exc=exc)


@celery_app.task(
    bind=True,
    max_retries=2,
    default_retry_delay=120,
    name="tasks.auto_full_pipeline",
)
def auto_full_pipeline_task(self, limit: int = None):
    """
    Scheduled task: fetch unread complaint emails, reconcile every transaction,
    send reply emails with results, and mark emails as read.

    Triggered automatically by Celery Beat every 30 minutes.
    Can also be triggered manually via POST /api/email/fetch.
    """
    import asyncio
    from app.utils.config import get_settings as _get_settings

    # Late import to avoid circular dependency
    from app.services.pipeline_service import process_full_pipeline as _process_full_pipeline

    _settings = _get_settings()
    effective_limit = limit if limit is not None else _settings.PIPELINE_EMAIL_LIMIT

    try:
        logger.info("[auto-pipeline] Scheduled run started | limit=%s", effective_limit)
        result = asyncio.run(
            _process_full_pipeline(
                recipient_email=_settings.IMAP_EMAIL,
                limit=effective_limit,
            )
        )
        summary = {
            "emails_fetched": result.fetched_emails_count,
            "transactions_processed": result.processed_transactions_count,
            "reply_emails_sent": result.feedback_emails_sent,
            "errors": result.errors,
        }
        logger.info("[auto-pipeline] Completed | %s", summary)
        return summary

    except Exception as exc:
        logger.error("[auto-pipeline] Failed: %s", exc)
        raise self.retry(exc=exc, countdown=120)


@celery_app.task(name="tasks.health_check")
def health_check_task():
    """Simple health check task"""
    return {"status": "healthy", "message": "Celery worker is running"}
