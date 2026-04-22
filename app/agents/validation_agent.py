"""Validation agent."""

import logging

from app.services.groq_service import GroqService
from app.workflows.state import WorkflowState

logger = logging.getLogger(__name__)


class ValidationAgent:
    """Agent 3: Validate extracted data"""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        """
        Process: Validate required fields

        Args:
            state: Workflow state

        Returns:
            Updated state
        """
        try:
            state.add_log("ValidationAgent: Validating extracted data")

            if not state.parsed_data:
                state.add_error("No parsed data to validate")
                state.validation_result = {
                    "is_valid": False,
                    "reason": "No parsed data",
                }
                return state

            # Initialize Groq service for validation
            groq_service = GroqService()

            # Validate
            validation = groq_service.validate_extracted_data(state.parsed_data)
            state.validation_result = validation

            if validation["is_valid"]:
                state.validated = True
                state.add_log("✓ Data validation passed")
            else:
                state.validated = False
                missing = validation.get("missing_fields", [])
                errors = validation.get("errors", [])
                state.add_error(
                    f"Validation failed - Missing: {missing}, Errors: {errors}"
                )

            return state

        except Exception as e:
            state.add_error(f"ValidationAgent error: {str(e)}")
            logger.error(f"ValidationAgent error: {e}")
            return state
