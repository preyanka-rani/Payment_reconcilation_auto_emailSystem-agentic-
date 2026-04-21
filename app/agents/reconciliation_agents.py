"""
LangGraph workflow agents
"""

import logging
from app.workflows.state import WorkflowState
from app.services.groq_service import GroqService
from app.db.queries import PaymentQueries, ReconciliationQueries
from typing import Dict, Optional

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


class ReconciliationAgent:
    """Agent 4: Run database reconciliation queries"""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        """
        Process: Run MySQL queries to verify payment

        Args:
            state: Workflow state

        Returns:
            Updated state
        """
        try:
            state.add_log("ReconciliationAgent: Running reconciliation checks")

            if not state.validated:
                state.add_log("Skipping reconciliation - validation failed")
                return state

            transaction_id = state.parsed_data.get("transaction_id")
            pay_unique_id = state.parsed_data.get("pay_unique_id")

            # Check challan
            state.add_log(f"Checking challan for transaction_id: {transaction_id}")
            challan = PaymentQueries.check_challan(transaction_id)
            if challan:
                state.challan_found = True
                state.reconciliation_result["challan"] = challan
                state.add_log(f"✓ Challan found: {challan.get('challan_number')}")
            else:
                state.add_log("✗ No challan found")

            # Check payment
            state.add_log(f"Checking payment for pay_unique_id: {pay_unique_id}")
            payment = PaymentQueries.check_pg_payment(pay_unique_id)
            if payment:
                state.payment_found = True
                state.reconciliation_result["payment"] = payment
                state.add_log(f"✓ Payment found: {payment.get('transaction_id')}")
            else:
                state.add_log("✗ No payment found")

            # Check payment history (duplicates)
            state.add_log("Checking payment history for duplicates")
            payment_history = PaymentQueries.check_payment_history(pay_unique_id)
            state.payment_history = payment_history
            if len(payment_history) > 1:
                state.add_log(
                    f"⚠ Found {len(payment_history)} payments with same ID (possible duplicate)"
                )
            else:
                state.add_log("✓ No duplicate payments found")

            # Extract client_id if available
            client_id = challan.get("client_id") if challan else None
            if client_id:
                # Check client history
                client_history = PaymentQueries.check_client_history(
                    client_id, transaction_id
                )
                state.client_history = client_history
                state.add_log(f"Found {len(client_history)} client history records")

                # Check division status
                division_id = challan.get("division_id") if challan else None
                if division_id:
                    division = PaymentQueries.check_division_status(division_id)
                    state.division_status = division
                    if division:
                        state.add_log(f"Division status: {division.get('status')}")

            return state

        except Exception as e:
            state.add_error(f"ReconciliationAgent error: {str(e)}")
            logger.error(f"ReconciliationAgent error: {e}")
            return state


class DecisionAgent:
    """Agent 5: Make decision based on reconciliation results"""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        """
        Process: Determine SUCCESS/FAILED/DUPLICATE/HOLD decision

        Args:
            state: Workflow state

        Returns:
            Updated state
        """
        try:
            state.add_log("DecisionAgent: Making decision")

            if not state.validated:
                state.decision = "FAILED"
                state.decision_reason = "Validation failed - Required fields missing"
                state.add_log(f"Decision: {state.decision}")
                return state

            # Decision logic
            if len(state.payment_history) > 1:
                # Duplicate payment
                state.decision = "DUPLICATE"
                state.decision_reason = (
                    f"Payment ID appears {len(state.payment_history)} times in history"
                )
            elif state.challan_found and state.payment_found:
                # Both found - SUCCESS
                state.decision = "SUCCESS"
                challan = state.reconciliation_result.get("challan", {})
                payment = state.reconciliation_result.get("payment", {})

                # Verify amounts match
                challan_amount = challan.get("amount", 0)
                payment_amount = payment.get("amount", 0)

                if abs(float(challan_amount) - float(payment_amount)) < 0.01:
                    state.decision_reason = "Challan and payment verified successfully"
                else:
                    state.decision = "HOLD"
                    state.decision_reason = f"Amount mismatch: Challan {challan_amount} vs Payment {payment_amount}"
            elif state.challan_found:
                # Challan exists but no payment
                state.decision = "HOLD"
                state.decision_reason = "Challan found but payment gateway record missing - manual review needed"
            elif state.payment_found:
                # Payment exists but no challan
                state.decision = "HOLD"
                state.decision_reason = "Payment found but challan record missing - possible wrong transaction ID"
            else:
                # Nothing found
                state.decision = "FAILED"
                state.decision_reason = "No matching challan or payment found in system"

            # Check division status
            if (
                state.division_status
                and state.division_status.get("status") != "ACTIVE"
            ):
                state.decision = "HOLD"
                state.decision_reason = (
                    f"Division status is {state.division_status.get('status')}"
                )

            state.add_log(f"Decision: {state.decision}")
            state.add_log(f"Reason: {state.decision_reason}")

            return state

        except Exception as e:
            state.add_error(f"DecisionAgent error: {str(e)}")
            logger.error(f"DecisionAgent error: {e}")
            state.decision = "HOLD"
            state.decision_reason = "Internal error during decision making"
            return state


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
