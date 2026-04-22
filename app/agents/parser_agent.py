"""LLM parser agent."""

import logging

from app.services.groq_service import GroqService
from app.workflows.state import WorkflowState

logger = logging.getLogger(__name__)


class ParserAgent:
    """Agent 2: Parse email content using Groq LLM"""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        """
        Process: Use LLM to extract structured data from email

        Args:
            state: Workflow state

        Returns:
            Updated state
        """
        try:
            state.add_log("ParserAgent: Starting LLM-based parsing")

            # Get email body
            email_body = state.email_data.get("body", "")
            if not email_body:
                state.add_error("No email body found")
                return state

            # Initialize Groq service
            groq_service = GroqService()

            # Parse using LLM
            parsed = groq_service.parse_email_content(email_body)

            if "error" in parsed:
                state.add_error(f"LLM parsing failed: {parsed['error']}")
                return state

            state.parsed_data = parsed
            state.add_log(
                f"Parsed data: transaction_id={parsed.get('transaction_id')}, amount={parsed.get('amount')}"
            )

            return state

        except Exception as e:
            state.add_error(f"ParserAgent error: {str(e)}")
            logger.error(f"ParserAgent error: {e}")
            return state
