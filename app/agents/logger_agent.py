"""Database logger agent."""

import logging

from app.db.queries import ReconciliationQueries
from app.workflows.state import WorkflowState

logger = logging.getLogger(__name__)


class LoggerAgent:
    """Agent 7: Store logs in database"""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        """
        Process: Save workflow to database

        Args:
            state: Workflow state

        Returns:
            Updated state
        """
        try:
            state.add_log("LoggerAgent: Saving to database")

            # Create log entry
            email_from = state.email_data.get("from", "unknown")
            email_subject = state.email_data.get("subject", "no subject")

            log_id = ReconciliationQueries.create_log(
                email_from=email_from,
                email_subject=email_subject,
                parsed_data=state.parsed_data,
                validation_status="VALID" if state.validated else "INVALID",
            )

            state.log_id = log_id
            state.add_log(f"Log created with ID: {log_id}")

            # Update log with reconciliation results
            ReconciliationQueries.update_log_reconciliation(
                log_id=log_id,
                reconciliation_result=state.reconciliation_result,
                decision=state.decision,
                decision_reason=state.decision_reason,
            )

            state.add_log(f"Log updated with decision: {state.decision}")

            return state

        except Exception as e:
            state.add_error(f"LoggerAgent error: {str(e)}")
            logger.error(f"LoggerAgent error: {e}")
            return state
