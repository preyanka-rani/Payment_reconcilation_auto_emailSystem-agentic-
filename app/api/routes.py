"""
FastAPI routes for email processing
"""

import html
import logging
import re
from datetime import datetime
from typing import Dict, List

from fastapi import APIRouter, HTTPException, Depends, Query
from app.api.schemas import (
    ComplaintEmailResponse,
    ComplaintTransactionResponse,
    ProcessEmailRequest,
    ProcessingResultResponse,
    ReconciliationLogResponse,
    TaskStatusResponse,
    StatisticsResponse,
    HealthCheckResponse,
    UnreadComplaintFetchResponse,
)
from app.workflows.orchestration import run_workflow_sync
from app.services.email_ingest import EmailIngestService
from app.services.tasks import process_email_task, fetch_and_process_emails_task
from app.services.celery_app import celery_app
from app.db.queries import ReconciliationQueries, PaymentQueries
from app.db.connection import DatabasePool

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["email-processing"])

MUTATION_KEYWORDS = [
    "mutation",
    "e-mutation",
    "e namjari",
    "e-namjari",
    "ministry of land",
    "merchant payment",
    "dispute",
    "complaint",
    "bill information not updated",
]


def _clean_html_cell(raw: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def _normalize_header(header: str) -> str:
    return re.sub(r"\s+", " ", header.strip().lower())


def _extract_rows_from_html_table(body: str) -> List[Dict[str, str]]:
    rows = []
    tr_matches = re.findall(
        r"<tr[^>]*>(.*?)</tr>", body, flags=re.IGNORECASE | re.DOTALL
    )
    if not tr_matches:
        return rows

    table_rows = []
    for tr in tr_matches:
        cells = re.findall(
            r"<t[dh][^>]*>(.*?)</t[dh]>", tr, flags=re.IGNORECASE | re.DOTALL
        )
        cleaned = [_clean_html_cell(c) for c in cells]
        cleaned = [c for c in cleaned if c]
        if cleaned:
            table_rows.append(cleaned)

    if len(table_rows) < 2:
        return rows

    headers = table_rows[0]
    header_line = " ".join(_normalize_header(h) for h in headers)
    if "txn" not in header_line and "transaction" not in header_line:
        # Some emails may include text rows before the actual header
        for idx, candidate in enumerate(table_rows):
            line = " ".join(_normalize_header(h) for h in candidate)
            if "txn" in line or "transaction" in line:
                headers = candidate
                table_rows = table_rows[idx + 1 :]
                break
        else:
            return rows
    else:
        table_rows = table_rows[1:]

    for row in table_rows:
        if len(row) < 2:
            continue
        mapped = {}
        for i, value in enumerate(row):
            key = headers[i] if i < len(headers) else f"col_{i + 1}"
            mapped[key] = value
        rows.append(mapped)
    return rows


def _pick_value(source_fields: Dict[str, str], aliases: List[str]) -> str:
    for key, value in source_fields.items():
        key_norm = _normalize_header(key)
        if any(alias in key_norm for alias in aliases):
            return value
    return ""


def _extract_email_address(raw_sender: str) -> str:
    match = re.search(
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", raw_sender or ""
    )
    return match.group(0).lower() if match else (raw_sender or "").strip().lower()


def _detect_gateway(sender: str, subject: str, body: str) -> str:
    probe = f"{sender} {subject} {body}".lower()
    if "@nagad" in probe or "nagad" in probe:
        return "Nagad"
    if "@upay" in probe or "upay" in probe:
        return "Upay"
    if "@bkash" in probe or "bkash" in probe:
        return "bKash"
    return "Unknown"


def _to_complaint_transaction(
    source_fields: Dict[str, str],
) -> ComplaintTransactionResponse:
    ticket_id = _pick_value(source_fields, ["ticket id", "ticketid", "ticket"])
    tx_id = _pick_value(source_fields, ["txn id", "transaction id", "trx id"])
    merchant_invoice = _pick_value(
        source_fields,
        [
            "merchant invoice",
            "merchant trx",
            "merchant transaction",
            "merchant invoice no",
            "ref_1",
            "merchant invoice number",
            "merchant trx id",
        ],
    )
    amount_text = _pick_value(source_fields, ["amount", "txn amount"])
    dt = _pick_value(
        source_fields, ["transaction date", "date", "date & time", "transaction_date"]
    )
    amount_val = None
    if amount_text:
        match = re.search(r"\d+(?:\.\d+)?", amount_text.replace(",", ""))
        if match:
            try:
                amount_val = float(match.group(0))
            except ValueError:
                amount_val = None

    return ComplaintTransactionResponse(
        ticket_id=ticket_id or None,
        transaction_id=tx_id or None,
        mutation_invoice_no=merchant_invoice or None,
        amount=amount_val,
        date=dt or None,
    )


def _find_keyword_hits(text: str) -> List[str]:
    text_norm = text.lower()
    return [kw for kw in MUTATION_KEYWORDS if kw in text_norm]


@router.get("/email/unread-complaints", response_model=UnreadComplaintFetchResponse)
async def unread_complaints_endpoint(limit: int = Query(20, ge=1, le=100)):
    """
    Fetch unread emails and extract mutation payment complaint rows.

    This endpoint only reads unread emails and returns parsed complaint info.
    It does not mark emails as read.
    """
    try:
        email_service = EmailIngestService()
        unread_emails = email_service.fetch_unread_emails(limit=limit)

        matched_items: List[ComplaintEmailResponse] = []
        extracted_total = 0

        for mail in unread_emails:
            subject = mail.get("subject", "") or ""
            body = mail.get("body", "") or ""
            raw_from = mail.get("from", "") or ""
            from_email = _extract_email_address(raw_from)

            keyword_hits = _find_keyword_hits(f"{subject} {body}")
            if not keyword_hits:
                continue

            gateway = _detect_gateway(from_email, subject, body)
            rows = _extract_rows_from_html_table(body)
            tx_rows = [_to_complaint_transaction(r) for r in rows]
            tx_rows = [
                t
                for t in tx_rows
                if t.transaction_id or t.mutation_invoice_no or t.amount is not None
            ]

            extracted_total += len(tx_rows)
            matched_items.append(
                ComplaintEmailResponse(
                    gateway=gateway,
                    email_subject=subject,
                    sender=from_email,
                    transactions=tx_rows,
                )
            )

        matched_count = len(matched_items)
        return UnreadComplaintFetchResponse(
            status="success",
            message=f"Successfully fetched and parsed {matched_count} unread emails.",
            total_transactions_found=extracted_total,
            data=matched_items,
        )

    except Exception as e:
        logger.error(f"Error extracting unread complaints: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/email/process", response_model=ProcessingResultResponse)
async def process_email_endpoint(request: ProcessEmailRequest):
    """
    Process an email manually

    Args:
        request: Email processing request

    Returns:
        Processing result with decision
    """
    try:
        # Prepare email data
        email_data = {
            "from": request.from_email,
            "to": [],
            "subject": request.subject,
            "body": request.body,
            "attachments": [],
        }

        # Run workflow synchronously
        final_state = run_workflow_sync(email_data)

        # Return result
        return ProcessingResultResponse(
            success=final_state.decision != "FAILED",
            decision=final_state.decision,
            log_id=final_state.log_id,
            feedback_sent=final_state.feedback_sent,
            logs=final_state.logs,
            errors=final_state.errors,
        )

    except Exception as e:
        logger.error(f"Error processing email: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/email/fetch")
async def fetch_emails_endpoint(limit: int = Query(10, ge=1, le=100)):
    """
    Fetch unread emails and queue for processing

    Args:
        limit: Maximum emails to fetch

    Returns:
        Task summary
    """
    try:
        # Queue async task
        task = fetch_and_process_emails_task.delay(limit=limit)

        return {
            "task_id": task.id,
            "status": "processing",
            "message": f"Queued fetch task for up to {limit} emails",
        }

    except Exception as e:
        logger.error(f"Error fetching emails: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/task/{task_id}", response_model=TaskStatusResponse)
async def get_task_status(task_id: str):
    """
    Get status of a processing task

    Args:
        task_id: Celery task ID

    Returns:
        Task status and result
    """
    try:
        task_result = celery_app.AsyncResult(task_id)

        return TaskStatusResponse(
            task_id=task_id,
            status=task_result.state,
            result=task_result.result if task_result.ready() else None,
        )

    except Exception as e:
        logger.error(f"Error getting task status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/logs", response_model=list)
async def get_logs(
    limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)
):
    """
    Get reconciliation logs

    Args:
        limit: Number of logs to return
        offset: Pagination offset

    Returns:
        List of logs
    """
    try:
        logs = ReconciliationQueries.get_logs(limit=limit, offset=offset)
        return logs or []

    except Exception as e:
        logger.error(f"Error fetching logs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/log/{log_id}", response_model=dict)
async def get_log(log_id: int):
    """
    Get a specific log entry

    Args:
        log_id: Log ID

    Returns:
        Log details
    """
    try:
        log = ReconciliationQueries.get_log(log_id)
        if not log:
            raise HTTPException(status_code=404, detail="Log not found")
        return log

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching log: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/{log_id}")
async def get_status(log_id: int):
    """
    Get processing status for a log ID

    Args:
        log_id: Log ID

    Returns:
        Status information
    """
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
        logger.error(f"Error getting status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/stats", response_model=StatisticsResponse)
async def get_statistics():
    """
    Get system statistics

    Returns:
        Statistics summary
    """
    try:
        decision_stats = ReconciliationQueries.get_decision_stats()

        return StatisticsResponse(
            total_processed=sum(decision_stats.values()),
            success_count=decision_stats.get("SUCCESS", 0),
            failed_count=decision_stats.get("FAILED", 0),
            duplicate_count=decision_stats.get("DUPLICATE", 0),
            hold_count=decision_stats.get("HOLD", 0),
            feedback_sent_count=0,  # Can implement if needed
        )

    except Exception as e:
        logger.error(f"Error getting statistics: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/health", response_model=HealthCheckResponse)
async def health_check():
    """
    Health check endpoint

    Returns:
        System health status
    """
    try:
        # Check database
        db_status = "healthy"
        try:
            DatabasePool.initialize()
            from app.db.connection import execute_query

            execute_query("SELECT 1")
        except Exception as e:
            db_status = f"unhealthy: {str(e)}"

        # Check celery
        celery_status = "healthy"
        try:
            from app.services.tasks import health_check_task

            result = health_check_task.apply_async(countdown=0)
            if not result.ready():
                celery_status = "checking"
        except Exception as e:
            celery_status = f"unhealthy: {str(e)}"

        return HealthCheckResponse(
            status=(
                "healthy"
                if db_status == "healthy" and "unhealthy" not in celery_status
                else "degraded"
            ),
            database=db_status,
            celery=celery_status,
            timestamp=datetime.now(),
        )

    except Exception as e:
        logger.error(f"Health check error: {e}")
        return HealthCheckResponse(
            status="unhealthy",
            database="error",
            celery="error",
            timestamp=datetime.now(),
        )
