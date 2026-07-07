"""MailAgent: Dispatch feedback email via SMTP with mirrored table + threading headers."""

import logging
from datetime import datetime
from app.workflows.state import WorkflowState
from app.services.email_send import EmailSendService
from app.db.queries import ReconciliationQueries

logger = logging.getLogger(__name__)


class MailAgent:
    """Agent 6: Send colour-coded feedback reply preserving the original complaint table."""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        try:
            state.add_log("MailAgent: Preparing feedback email")

            if not state.email_data:
                state.add_error("No email data for feedback")
                return state

            recipient_email = state.email_data.get("from", "")
            if not recipient_email:
                state.add_error("No recipient email address")
                return state

            subject = state.email_data.get("subject", "")
            reply_subject = subject if subject.lower().startswith("re:") else f"Re: {subject}"

            gateway = state.email_data.get("_gateway", "")

            all_tx_rows = state.email_data.get("_all_tx_rows") or []
            all_raw_rows = state.email_data.get("_all_raw_rows") or []

            if all_tx_rows and all_raw_rows:
                feedbacks = []
                remarks = []

                for i, txn in enumerate(all_tx_rows):
                    if i == 0:
                        feedbacks.append(
                            "Success" if state.decision == "SUCCESS" else
                            "Hold" if state.decision == "HOLD" else
                            "Failed"
                        )
                        remarks.append(state.decision_reason)
                    else:
                        feedbacks.append("Pending")
                        remarks.append("Awaiting reconciliation")

                feedback_data = {
                    "transactions": [
                        {
                            "transaction_id": t.get("transaction_id", ""),
                            "amount": t.get("amount", ""),
                            "date": t.get("date", ""),
                            "status": feedbacks[i] if i < len(feedbacks) else "Pending",
                            "reconciled_status": "SUCCESSFUL" if feedbacks[i] == "Success" else "FAILED",
                            "claim_type": gateway or "payment gateway",
                        }
                        for i, t in enumerate(all_tx_rows)
                    ],
                    "gateway": gateway,
                }

                message_id = state.email_data.get("message_id", "")
                cc_emails = state.email_data.get("cc") or []

                email_service = EmailSendService()
                success = email_service.send_mirrored_reply_sync(
                    recipient_email=recipient_email,
                    subject=reply_subject,
                    raw_rows=all_raw_rows,
                    feedbacks=feedbacks,
                    remarks=remarks,
                    gateway=gateway,
                    in_reply_to=message_id,
                    references=message_id,
                    cc_emails=cc_emails,
                )

                if success:
                    state.feedback_sent = True
                    state.feedback_sent_at = datetime.now().isoformat()
                    state.add_log(f"Feedback email sent to {recipient_email} ({len(feedbacks)} rows)")

                    if state.log_id:
                        try:
                            ReconciliationQueries.mark_feedback_sent(state.log_id)
                        except Exception as log_exc:
                            state.add_log(f"Warning: could not mark feedback_sent in DB: {log_exc}")
                else:
                    state.add_error(f"Failed to send mirrored reply to {recipient_email}")

                return state

            feedback_data = {
                "decision": state.decision,
                "reason": state.decision_reason,
                "transaction_id": state.parsed_data.get("transaction_id", "N/A"),
                "amount": state.parsed_data.get("amount", "N/A"),
                "currency": state.parsed_data.get("currency", "INR"),
            }

            email_service = EmailSendService()
            success = email_service.send_sync(
                recipient_email=recipient_email,
                subject=reply_subject,
                feedback_data=feedback_data,
            )

            if success:
                state.feedback_sent = True
                state.feedback_sent_at = datetime.now().isoformat()
                state.add_log(f"Feedback email sent to {recipient_email}")

                if state.log_id:
                    try:
                        ReconciliationQueries.mark_feedback_sent(state.log_id)
                    except Exception as log_exc:
                        state.add_log(f"Warning: could not mark feedback_sent in DB: {log_exc}")
            else:
                state.add_error(f"Failed to send feedback email to {recipient_email}")

            return state

        except Exception as e:
            state.add_error(f"MailAgent error: {str(e)}")
            logger.error("MailAgent error: %s", e)
            return state
