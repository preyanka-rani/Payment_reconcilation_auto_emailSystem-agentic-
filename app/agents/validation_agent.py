"""ValidationAgent: Check mandatory fields in parsed data."""

import logging
from app.workflows.state import WorkflowState
from app.services.groq_service import GroqService

logger = logging.getLogger(__name__)


class ValidationAgent:
    """Agent 3: Validate that parsed data contains all mandatory fields."""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        try:
            state.add_log("ValidationAgent: Validating extracted data")

            if not state.parsed_data:
                state.add_error("No parsed data to validate")
                state.validation_result = {"is_valid": False, "missing_fields": ["all"], "errors": ["No parsed data"]}
                state.validated = False
                return state

            required_fields = ["transaction_id", "pay_unique_id", "amount"]
            missing = []
            errors = []

            for field in required_fields:
                val = state.parsed_data.get(field)
                if val is None or val == "":
                    missing.append(field)

            amount = state.parsed_data.get("amount")
            if amount is not None and amount != "":
                try:
                    amt = float(amount)
                    if amt <= 0:
                        errors.append("Amount must be greater than 0")
                except (ValueError, TypeError):
                    errors.append("Invalid amount format")
            elif "amount" not in missing:
                missing.append("amount")

            if missing or errors:
                state.validation_result = {
                    "is_valid": False,
                    "missing_fields": missing,
                    "errors": errors,
                }
                state.validated = False
                state.add_error(
                    f"Validation failed — missing: {missing}, errors: {errors}"
                )
                return state

            groq_service = GroqService()
            llm_validation = groq_service.validate_extracted_data(state.parsed_data)

            if llm_validation.get("is_valid", False):
                state.validated = True
                state.validation_result = {"is_valid": True, "missing_fields": [], "errors": []}
                state.add_log("Validation passed")
            else:
                state.validated = False
                state.validation_result = llm_validation
                llm_missing = llm_validation.get("missing_fields", [])
                llm_errors = llm_validation.get("errors", [])
                state.add_error(
                    f"LLM validation found issues — missing: {llm_missing}, errors: {llm_errors}"
                )

            return state

        except Exception as e:
            state.add_error(f"ValidationAgent error: {str(e)}")
            logger.error("ValidationAgent error: %s", e)
            state.validated = False
            state.validation_result = {"is_valid": False, "missing_fields": [], "errors": [str(e)]}
            return state
