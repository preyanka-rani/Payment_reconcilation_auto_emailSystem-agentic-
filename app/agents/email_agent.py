"""Email extraction agent."""

import logging

from app.workflows.state import WorkflowState

logger = logging.getLogger(__name__)


class EmailAgent:
    """Agent 1: Extract email data"""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        """
        Process: Read email from queue and extract basic info

        Args:
            state: Workflow state

        Returns:
            Updated state
        """
        try:
            state.add_log("EmailAgent: Processing email data")

            # Email data should already be in state.email_data
            if not state.email_data:
                state.add_error("No email data provided")
                return state

            # Log extracted fields
            sender = state.email_data.get("from", "Unknown")
            subject = state.email_data.get("subject", "No subject")

            state.add_log(f"Email received from: {sender}")
            state.add_log(f"Subject: {subject}")

            return state

        except Exception as e:
            state.add_error(f"EmailAgent error: {str(e)}")
            logger.error(f"EmailAgent error: {e}")
            return state
