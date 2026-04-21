"""
Mail agent for sending feedback emails
"""

import logging
from app.workflows.state import WorkflowState
from app.services.email_send import EmailSendService
from app.db.queries import ReconciliationQueries

logger = logging.getLogger(__name__)


class MailAgent:
    """Agent 6: Send feedback email via SMTP"""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        """
        Process: Send feedback email to sender

        Args:
            state: Workflow state

        Returns:
            Updated state
        """
        try:
            state.add_log("MailAgent: Preparing feedback email")

            # Get recipient email
            recipient_email = state.email_data.get("from", "")
            if not recipient_email:
                state.add_error("No recipient email found")
                return state

            # Prepare feedback data
            feedback_data = {
                "decision": state.decision,
                "reason": state.decision_reason,
                "transaction_id": state.parsed_data.get("transaction_id", "N/A"),
                "amount": state.parsed_data.get("amount", "N/A"),
                "currency": state.parsed_data.get("currency", "INR"),
            }

            # Subject based on decision
            subject = f"Payment Verification Result - {state.decision}"

            # Send email
            email_service = EmailSendService()
            success = email_service.send_sync(
                recipient_email=recipient_email,
                subject=subject,
                feedback_data=feedback_data,
            )

            if success:
                state.feedback_sent = True
                from datetime import datetime

                state.feedback_sent_at = datetime.now().isoformat()
                state.add_log(f"✓ Feedback email sent to {recipient_email}")

                # Mark in database
                if state.log_id:
                    ReconciliationQueries.mark_feedback_sent(state.log_id)
                    state.add_log("✓ Feedback status marked in database")
            else:
                state.add_error(f"Failed to send feedback email to {recipient_email}")

            return state

        except Exception as e:
            state.add_error(f"MailAgent error: {str(e)}")
            logger.error(f"MailAgent error: {e}")
            return state
