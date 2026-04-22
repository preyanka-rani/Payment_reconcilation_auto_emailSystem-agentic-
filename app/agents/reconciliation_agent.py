"""Database reconciliation agent."""

import logging

from app.db.queries import PaymentQueries
from app.workflows.state import WorkflowState

logger = logging.getLogger(__name__)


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
