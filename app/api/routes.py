"""Thin FastAPI controller — validates requests, delegates to services/agents, returns responses."""

import logging
from datetime import datetime

from fastapi import APIRouter, HTTPException, Depends, Query

from app.api.schemas import (
    ComplaintEmailResponse,
    FullPipelineRequest,
    FullPipelineResponse,
    HealthCheckResponse,
    ProcessEmailRequest,
    ProcessingResultResponse,
    ReconciliationLogResponse,
    ReconcileTransactionRequest,
    ReconcileTransactionResponse,
    StatisticsResponse,
    TaskStatusResponse,
    UnreadComplaintFetchResponse,
)
from app.workflows.orchestration import run_workflow_sync
from app.services.email_ingest import EmailIngestService
from app.services.email_send import EmailSendService
from app.services.reconciliation_service import reconcile_transaction
from app.services.pipeline_service import process_full_pipeline
from app.services.tasks import process_email_task, fetch_and_process_emails_task
from app.services.celery_app import celery_app
from app.db.queries import ReconciliationQueries, PaymentQueries
from app.db.connection import DatabasePool
from app.utils.extraction_helpers import extract_transaction_items, extract_email_address, find_keyword_hits
from app.services.mysql_pool import MUTATION_KEYWORDS

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["email-processing"])


@router.get("/email/unread-complaints", response_model=UnreadComplaintFetchResponse)
async def unread_complaints_endpoint(limit: int = Query(20, ge=1, le=100)):
    """Fetch unread emails and extract mutation payment complaint rows."""
    try:
        email_service = EmailIngestService()
        unread_emails = email_service.fetch_unread_emails(limit=limit)

        matched_items: list[ComplaintEmailResponse] = []
        extracted_total = 0

        for mail in unread_emails:
            subject = mail.get("subject", "") or ""
            body = mail.get("body", "") or ""
            raw_from = mail.get("from", "") or ""
            from_email = extract_email_address(raw_from)

            keyword_hits = find_keyword_hits(f"{subject} {body}", MUTATION_KEYWORDS)

            attachment_paths = [
                a.get("path", "") for a in mail.get("attachments", []) if a.get("path")
            ]

            if not keyword_hits:
                if attachment_paths:
                    email_service.delete_attachments(attachment_paths)
                continue

            _, _, gateway, tx_rows, _ = extract_transaction_items(mail)

            if attachment_paths:
                email_service.delete_attachments(attachment_paths)

            extracted_total += len(tx_rows)
            matched_items.append(
                ComplaintEmailResponse(
                    gateway=gateway,
                    email_subject=subject,
                    sender=from_email,
                    transactions=tx_rows,
                )
            )

        return UnreadComplaintFetchResponse(
            status="success",
            message=f"Successfully fetched and parsed {len(matched_items)} unread emails.",
            total_transactions_found=extracted_total,
            data=matched_items,
        )

    except Exception as e:
        logger.error("Error extracting unread complaints: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/email/reconcile-transaction", response_model=ReconcileTransactionResponse)
async def reconcile_transaction_endpoint(request: ReconcileTransactionRequest):
    """Reconcile a single transaction using the full PDF-defined reconciliation flow."""
    try:
        return reconcile_transaction(
            request.transaction_id, request.mutation_invoice_no
        )
    except Exception as e:
        logger.exception("Reconcile error | tx=%s | invoice=%s",
                         request.transaction_id, request.mutation_invoice_no)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/email/full-pipeline", response_model=FullPipelineResponse)
async def full_pipeline_endpoint(request: FullPipelineRequest):
    """Run the complete unread-mail -> reconciliation -> feedback pipeline."""
    try:
        return await process_full_pipeline(
            recipient_email=request.email_address,
            limit=request.limit,
        )
    except Exception as e:
        logger.exception("Full pipeline error | email=%s", request.email_address)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/email/process", response_model=ProcessingResultResponse)
async def process_email_endpoint(request: ProcessEmailRequest):
    """Process a single email manually through the LangGraph workflow."""
    try:
        email_data = {
            "from": request.from_email,
            "to": [],
            "subject": request.subject,
            "body": request.body,
            "attachments": [],
        }
        final_state = run_workflow_sync(email_data)

        return ProcessingResultResponse(
            success=final_state.decision not in ("FAILED", ""),
            decision=final_state.decision or "FAILED",
            log_id=final_state.log_id,
            feedback_sent=final_state.feedback_sent,
            logs=final_state.logs,
            errors=final_state.errors,
        )
    except Exception as e:
        logger.error("Error processing email: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/email/fetch")
async def fetch_emails_endpoint(limit: int = Query(10, ge=1, le=100)):
    """Fetch unread emails and queue for async processing."""
    try:
        task = fetch_and_process_emails_task.delay(limit=limit)
        return {"task_id": task.id, "status": "processing",
                "message": f"Queued fetch task for up to {limit} emails"}
    except Exception as e:
        logger.error("Error fetching emails: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/task/{task_id}", response_model=TaskStatusResponse)
async def get_task_status(task_id: str):
    """Get status of a Celery processing task."""
    try:
        task_result = celery_app.AsyncResult(task_id)
        return TaskStatusResponse(
            task_id=task_id,
            status=task_result.state,
            result=task_result.result if task_result.ready() else None,
        )
    except Exception as e:
        logger.error("Error getting task status: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/logs", response_model=list)
async def get_logs(limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
    """Get reconciliation logs."""
    try:
        return ReconciliationQueries.get_logs(limit=limit, offset=offset) or []
    except Exception as e:
        logger.error("Error fetching logs: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/log/{log_id}", response_model=dict)
async def get_log(log_id: int):
    """Get a specific reconciliation log entry."""
    try:
        log = ReconciliationQueries.get_log(log_id)
        if not log:
            raise HTTPException(status_code=404, detail="Log not found")
        return log
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error fetching log: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/{log_id}")
async def get_status(log_id: int):
    """Get processing status for a log entry."""
    try:
        log = ReconciliationQueries.get_log(log_id)
        if not log:
            raise HTTPException(status_code=404, detail="Log not found")
        return {
            "log_id": log_id,
            "decision": log.get("decision"),
            "feedback_sent": log.get("feedback_sent"),
            "created_at": log.get("created_at"),
            "updated_at": log.get("updated_at"),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Error getting status: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/stats", response_model=StatisticsResponse)
async def get_statistics():
    """Get system decision statistics."""
    try:
        decision_stats = ReconciliationQueries.get_decision_stats()
        return StatisticsResponse(
            total_processed=sum(decision_stats.values()),
            success_count=decision_stats.get("SUCCESS", 0),
            failed_count=decision_stats.get("FAILED", 0),
            duplicate_count=decision_stats.get("DUPLICATE", 0),
            hold_count=decision_stats.get("HOLD", 0),
            feedback_sent_count=0,
        )
    except Exception as e:
        logger.error("Error getting statistics: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/health", response_model=HealthCheckResponse)
async def health_check():
    """System health check — database + Celery."""
    try:
        db_status = "healthy"
        try:
            DatabasePool.initialize()
            from app.db.connection import execute_query
            execute_query("SELECT 1")
        except Exception as e:
            db_status = f"unhealthy: {e}"

        celery_status = "healthy"
        try:
            from app.services.tasks import health_check_task
            result = health_check_task.apply_async(countdown=0)
            if not result.ready():
                celery_status = "checking"
        except Exception as e:
            celery_status = f"unhealthy: {e}"

        return HealthCheckResponse(
            status="healthy" if db_status == "healthy" and "unhealthy" not in celery_status else "degraded",
            database=db_status,
            celery=celery_status,
            timestamp=datetime.now(),
        )
    except Exception as e:
        logger.error("Health check error: %s", e)
        return HealthCheckResponse(
            status="unhealthy", database="error", celery="error",
            timestamp=datetime.now(),
        )
