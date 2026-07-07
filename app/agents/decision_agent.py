"""DecisionAgent: Evaluate reconciliation results and produce final decision."""

import logging
from app.workflows.state import WorkflowState

logger = logging.getLogger(__name__)


class DecisionAgent:
    """Agent 5: Determine SUCCESS / FAILED / DUPLICATE / HOLD from reconciliation trail."""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        try:
            state.add_log("DecisionAgent: Evaluating reconciliation results")

            if not state.validated:
                state.decision = "FAILED"
                state.decision_reason = "Validation failed — required fields missing"
                state.add_log(f"Decision: {state.decision} — {state.decision_reason}")
                return state

            trail = state.reconciliation_result.get("trail", [])
            challan_found = state.challan_found
            payment_found = state.payment_found
            pg_payment = state.reconciliation_result.get("pg_payment") or {}
            pg_status = state.reconciliation_result.get("pg_status")
            alt_success_tx = state.reconciliation_result.get("alt_success_tx")
            divisional_payment = state.reconciliation_result.get("divisional_payment")
            divisional_status = state.reconciliation_result.get("divisional_status")
            is_court_fee = state.reconciliation_result.get("is_court_fee", False)
            court_fee_row = state.reconciliation_result.get("court_fee_row")
            history_found = state.reconciliation_result.get("history_found", False)
            pg_attempt_count = state.reconciliation_result.get("pg_attempt_count", 0)
            pg_has_success = state.reconciliation_result.get("pg_has_success_status", True)

            if challan_found:
                state.decision = "SUCCESS"
                state.decision_reason = "Found and verified directly in pg_service.challan"
                state.add_log("Decision: SUCCESS (challan verified)")
                return state

            if not payment_found:
                if history_found:
                    state.decision = "FAILED"
                    state.decision_reason = (
                        "No active pg_payments record — found only in history. "
                        "Payment was processed but no active record exists."
                    )
                else:
                    invoice_no = state.parsed_data.get("pay_unique_id", "")
                    if invoice_no and len(str(invoice_no).strip()) > 10:
                        state.decision = "HOLD"
                        state.decision_reason = "LSG BKash payment — requires manual review"
                    else:
                        state.decision = "FAILED"
                        state.decision_reason = (
                            "No matching challan or payment record found in system"
                        )
                state.add_log(f"Decision: {state.decision} — {state.decision_reason}")
                return state

            if pg_status is not None and pg_status != 1:
                if alt_success_tx:
                    state.decision = "FAILED"
                    state.decision_reason = (
                        f"This transaction ({state.parsed_data.get('transaction_id', '')}) "
                        f"is Failed, but the user already succeeded via {alt_success_tx}"
                    )
                else:
                    STATUS_LABELS = {0: "Pending", 2: "Processing", -1: "Failed", -2: "Reversed"}
                    label = STATUS_LABELS.get(pg_status, f"Status={pg_status}")
                    state.decision = "FAILED"
                    state.decision_reason = f"Payment status is {label} — not completed successfully"
                state.add_log(f"Decision: {state.decision} — {state.decision_reason}")
                return state

            if is_court_fee:
                if court_fee_row and court_fee_row.get("status") in (1, 2):
                    state.decision = "SUCCESS"
                    state.decision_reason = (
                        f"Court fee (20 TK) verified in mutationpublic_ext.court_fee_details "
                        f"(status={court_fee_row.get('status')})"
                    )
                elif court_fee_row:
                    state.decision = "FAILED"
                    state.decision_reason = (
                        f"Court fee (20 TK) found in court_fee_details but "
                        f"status={court_fee_row.get('status')} is not Success (expected 1 or 2)"
                    )
                else:
                    state.decision = "FAILED"
                    state.decision_reason = "Court fee (20 TK) not found in court_fee_details"
                state.add_log(f"Decision: {state.decision} — {state.decision_reason}")
                return state

            if not divisional_payment:
                divisional_rows = state.reconciliation_result.get("divisional_rows", [])
                if divisional_rows and pg_attempt_count == 1 and pg_has_success:
                    state.decision = "HOLD"
                    state.decision_reason = (
                        "Transaction ID mismatch in divisional DB but only 1 pg_payments "
                        "attempt (Success) — possible sync glitch. Requires manual review."
                    )
                elif divisional_rows:
                    state.decision = "FAILED"
                    state.decision_reason = (
                        f"Found {len(divisional_rows)} record(s) in divisional DB but none "
                        f"matched the transaction_id"
                    )
                else:
                    pay_id = state.reconciliation_result.get("pay_id")
                    if pay_id:
                        state.decision = "HOLD"
                        state.decision_reason = (
                            f"Not found in divisional DB (pay_id={pay_id}) — possible data sync issue. "
                            "Requires manual review."
                        )
                    else:
                        state.decision = "HOLD"
                        state.decision_reason = (
                            "Divisional DB check skipped (no pay_id) — requires manual review"
                        )
                state.add_log(f"Decision: {state.decision} — {state.decision_reason}")
                return state

            if divisional_status == 1:
                state.decision = "SUCCESS"
                divisional_db = state.reconciliation_result.get("divisional_db_name", "divisional_db")
                state.decision_reason = (
                    f"Verified in {divisional_db}.payments (Transaction ID matched, Status: 1)"
                )
            else:
                state.decision = "FAILED"
                state.decision_reason = (
                    f"Found in divisional DB but status={divisional_status} (expected 1)"
                )

            payment_history = state.payment_history
            if (
                state.decision == "SUCCESS"
                and payment_history
                and len(payment_history) > 1
            ):
                state.decision = "DUPLICATE"
                state.decision_reason = (
                    f"Transaction succeeded but {len(payment_history)} payments "
                    f"found with same ID — possible duplicate"
                )

            state.add_log(f"Decision: {state.decision} — {state.decision_reason}")
            return state

        except Exception as e:
            state.add_error(f"DecisionAgent error: {str(e)}")
            logger.error("DecisionAgent error: %s", e)
            state.decision = "HOLD"
            state.decision_reason = f"Internal error during decision making: {str(e)}"
            return state
