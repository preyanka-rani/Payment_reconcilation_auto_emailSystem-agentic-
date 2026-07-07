"""End-to-end pipeline: fetch -> extract -> reconcile -> reply -> mark read."""

import logging
from typing import List

import mysql.connector

from app.api.schemas import (
    FullPipelineResponse,
    FullPipelineEmailResponse,
    FullPipelineTransactionResponse,
    ReconcileTransactionResponse,
)
from app.services.mysql_pool import settings
from app.services.email_ingest import EmailIngestService
from app.services.email_send import EmailSendService
from app.services.reconciliation_service import reconcile_transaction
from app.utils.extraction_helpers import extract_transaction_items, extract_email_address

logger = logging.getLogger(__name__)


async def process_full_pipeline(
    recipient_email: str, limit: int
) -> FullPipelineResponse:
    logger.info(
        "[full-pipeline] Starting | recipient_email=%s | limit=%s",
        recipient_email, limit,
    )

    email_service = EmailIngestService()
    sender_service = EmailSendService()
    unread_emails = email_service.fetch_unread_emails(limit=limit)

    processed_emails: List[FullPipelineEmailResponse] = []
    processed_transactions_count = 0
    feedback_emails_sent = 0
    errors: List[str] = []

    for mail in unread_emails:
        msg_id = mail.get("msg_id")
        original_message_id = mail.get("message_id", "")
        cc_raw = mail.get("cc") or ()
        cc_emails = [
            extract_email_address(addr)
            for addr in cc_raw
            if extract_email_address(addr)
        ]
        sender, subject, gateway, transactions, raw_rows = extract_transaction_items(mail)

        logger.info(
            "[full-pipeline] Email | msg_id=%s | sender=%s | gateway=%s | txns=%s",
            msg_id, sender, gateway, len(transactions),
        )

        processed_transaction_items: List[FullPipelineTransactionResponse] = []
        feedbacks: List[str] = []
        remarks: List[str] = []

        for transaction in transactions:
            tx_id = transaction.transaction_id or ""
            invoice_no = transaction.mutation_invoice_no or ""

            logger.info(
                "[full-pipeline] Reconciling | tx_id=%s | invoice_no=%s",
                tx_id, invoice_no,
            )

            try:
                reconciliation = reconcile_transaction(tx_id, invoice_no)
            except mysql.connector.errors.Error as db_exc:
                logger.exception(
                    "[full-pipeline] DB error | tx_id=%s | invoice_no=%s | %s",
                    tx_id, invoice_no, db_exc,
                )
                reconciliation = ReconcileTransactionResponse(
                    transaction_id=tx_id or None,
                    mutation_invoice_no=invoice_no or "",
                    status="Hold",
                    reconciliation_source="db_error",
                    message=f"DB unreachable during reconciliation ({db_exc}). Requires manual review.",
                )
            except Exception as unexpected_exc:
                logger.exception(
                    "[full-pipeline] Unexpected error | tx_id=%s | invoice_no=%s | %s",
                    tx_id, invoice_no, unexpected_exc,
                )
                reconciliation = ReconcileTransactionResponse(
                    transaction_id=tx_id or None,
                    mutation_invoice_no=invoice_no or "",
                    status="Hold",
                    reconciliation_source="unexpected_error",
                    message=(
                        f"Unexpected error during reconciliation "
                        f"({type(unexpected_exc).__name__}: {unexpected_exc}). "
                        "Requires manual review."
                    ),
                )

            processed_transactions_count += 1
            feedbacks.append(reconciliation.status)
            remarks.append(reconciliation.message)

            processed_transaction_items.append(
                FullPipelineTransactionResponse(
                    ticket_id=transaction.ticket_id,
                    transaction_id=transaction.transaction_id,
                    mutation_invoice_no=transaction.mutation_invoice_no,
                    amount=transaction.amount,
                    date=transaction.date,
                    status=reconciliation.status,
                    reconciliation_source=reconciliation.reconciliation_source,
                    message=reconciliation.message,
                    feedback_sent=False,
                )
            )

        if raw_rows:
            reply_subject = (
                subject if subject.lower().startswith("re:") else f"Re: {subject}"
            )
            feedback_sent = await sender_service.send_mirrored_reply(
                recipient_email=sender,
                subject=reply_subject,
                raw_rows=raw_rows,
                feedbacks=feedbacks,
                remarks=remarks,
                gateway=gateway,
                in_reply_to=original_message_id,
                references=original_message_id,
                cc_emails=cc_emails,
            )
            if feedback_sent:
                feedback_emails_sent += 1
                for item in processed_transaction_items:
                    item.feedback_sent = True
                logger.info(
                    "[full-pipeline] Reply sent | to=%s | rows=%s | msg_id=%s",
                    sender, len(raw_rows), msg_id,
                )
            else:
                errors.append(
                    f"Failed to send reply for subject='{subject}' ({len(raw_rows)} rows)"
                )
                logger.error(
                    "[full-pipeline] Reply FAILED | to=%s | msg_id=%s",
                    sender, msg_id,
                )

        if msg_id:
            try:
                email_service.mark_as_read(msg_id)
                logger.info("[full-pipeline] Marked as read | msg_id=%s", msg_id)
            except Exception as exc:
                err_msg = f"Failed to mark email {msg_id} as read: {exc}"
                errors.append(err_msg)
                logger.exception("[full-pipeline] %s", err_msg)

        attachment_paths = [
            a.get("path", "") for a in mail.get("attachments", []) if a.get("path")
        ]
        if attachment_paths:
            email_service.delete_attachments(attachment_paths)
            logger.info(
                "[full-pipeline] Deleted %s attachment(s) | msg_id=%s",
                len(attachment_paths), msg_id,
            )

        processed_emails.append(
            FullPipelineEmailResponse(
                msg_id=msg_id,
                sender=sender,
                email_subject=subject,
                gateway=gateway,
                transactions=processed_transaction_items,
            )
        )

    response = FullPipelineResponse(
        status="success",
        recipient_email=recipient_email,
        fetched_emails_count=len(unread_emails),
        processed_transactions_count=processed_transactions_count,
        feedback_emails_sent=feedback_emails_sent,
        data=processed_emails,
        errors=errors,
    )
    logger.info(
        "[full-pipeline] Done | emails=%s | txns=%s | replies=%s | errors=%s",
        response.fetched_emails_count,
        response.processed_transactions_count,
        response.feedback_emails_sent,
        len(response.errors),
    )
    return response
