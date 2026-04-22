"""Decision engine agent."""

import logging

from app.workflows.state import WorkflowState

logger = logging.getLogger(__name__)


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
