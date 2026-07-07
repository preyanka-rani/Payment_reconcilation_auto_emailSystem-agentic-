"""LoggerAgent: Persist complete workflow audit trail to the database."""

import logging
from app.workflows.state import WorkflowState
from app.db.queries import ReconciliationQueries

logger = logging.getLogger(__name__)


class LoggerAgent:
    """Agent 7: Save the full execution audit trail, decision, and errors into the DB."""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        try:
            state.add_log("LoggerAgent: Persisting workflow to database")

            email_from = state.email_data.get("from", "unknown")
            email_subject = state.email_data.get("subject", "") or "no subject"

            log_id = ReconciliationQueries.create_log(
                email_from=email_from,
                email_subject=email_subject,
                parsed_data=state.parsed_data,
                validation_status="VALID" if state.validated else "INVALID",
            )
            state.log_id = log_id
            state.add_log(f"Log entry created (ID: {log_id})")

            ReconciliationQueries.update_log_reconciliation(
                log_id=log_id,
                reconciliation_result=state.reconciliation_result,
                decision=state.decision,
                decision_reason=state.decision_reason,
            )
            state.add_log(f"Log updated with decision: {state.decision}")

            if state.errors:
                error_log = "; ".join(state.errors)
                logger.info("Workflow completed with errors | log_id=%s | errors=%s", log_id, error_log)

            return state

        except Exception as e:
            state.add_error(f"LoggerAgent DB error: {str(e)}")
            logger.error("LoggerAgent error: %s", e)
            return state
