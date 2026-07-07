"""ReconciliationAgent: Run the full PDF reconciliation flow against all DB clusters."""

import logging
from app.workflows.state import WorkflowState
from app.services.mysql_pool import (
    settings,
    COURT_FEE_AMOUNT,
    query_mysql_one,
    query_mysql_many,
    parse_client_unique_id,
    to_float,
    find_in_history,
)

logger = logging.getLogger(__name__)


class ReconciliationAgent:
    """Agent 4: Execute the 4-step reconciliation against pg_service, divisional, and court-fee DBs."""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        try:
            state.add_log("ReconciliationAgent: Running DB reconciliation checks")

            if not state.validated:
                state.add_log("Skipping reconciliation — validation failed")
                return state

            tx_id = state.parsed_data.get("transaction_id", "")
            invoice_no = state.parsed_data.get("pay_unique_id", "")

            if not tx_id and not invoice_no:
                state.add_error("No transaction_id or pay_unique_id to reconcile")
                return state

            state.reconciliation_result["trail"] = []
            trail = state.reconciliation_result["trail"]

            challan_row = query_mysql_one(
                """
                SELECT trns_req_id FROM challan
                WHERE trns_req_id = %s
                  AND challan_generation_status NOT IN (-50, 51, 50, -51, 99)
                LIMIT 1
                """,
                (tx_id,),
                database=settings.PG_SERVICE_DB_NAME,
            )
            if challan_row:
                state.challan_found = True
                state.reconciliation_result["challan"] = challan_row
                trail.append("Found and verified directly in pg_service.challan")
                state.add_log("Challan found directly in pg_service.challan — success path")
                return state

            trail.append("Not in pg_service.challan")
            state.add_log("No challan found in pg_service — proceeding to pg_payments")

            pg_payment = query_mysql_one(
                """
                SELECT pay_unique_id, transaction_id, amount, created_at, status, client_unique_id
                FROM pg_payments WHERE pay_unique_id = %s LIMIT 1
                """,
                (invoice_no,),
                database=settings.PG_SERVICE_DB_NAME,
            )

            if not pg_payment:
                trail.append("Not in pg_service.pg_payments")
                state.add_log("No payment found in pg_payments — checking history")

                history_found = find_in_history(invoice_no)
                state.reconciliation_result["history_found"] = history_found

                if history_found:
                    trail.append(
                        "Found in pg_payments_history "
                        "(was processed but no active pg_payments record)"
                    )
                    state.add_log("Found in pg_payments_history")
                else:
                    trail.append("Not in pg_payments_history either")
                    state.add_log("No record in pg_payments_history")

                return state

            state.payment_found = True
            state.reconciliation_result["pg_payment"] = pg_payment
            trail.append("Found in pg_payments")

            pg_status = pg_payment.get("status")
            state.reconciliation_result["pg_status"] = pg_status

            if pg_status != 1:
                STATUS_LABELS = {0: "Pending", 2: "Processing", -1: "Failed", -2: "Reversed"}
                label = STATUS_LABELS.get(pg_status, f"Status={pg_status}")
                trail.append(f"Payment status is not Success ({label})")
                state.add_log(f"pg_payments status={pg_status} ({label}) — not Success")

                cuid = pg_payment.get("client_unique_id", "") or ""
                if cuid:
                    other_success_rows = query_mysql_many(
                        """
                        SELECT transaction_id, client_unique_id
                        FROM pg_payments
                        WHERE client_unique_id = %s AND status = 1 AND transaction_id != %s
                        """,
                        (cuid, tx_id),
                        database=settings.PG_SERVICE_DB_NAME,
                    )
                    for alt_row in other_success_rows:
                        alt_tx = alt_row.get("transaction_id", "")
                        if not alt_tx:
                            continue
                        alt_cuid = alt_row.get("client_unique_id", "") or cuid
                        _, alt_app_id, alt_div_db = parse_client_unique_id(alt_cuid)
                        if not alt_app_id:
                            continue
                        div_confirm = query_mysql_one(
                            """
                            SELECT transaction_id FROM payments
                            WHERE application_id = %s AND transaction_id = %s LIMIT 1
                            """,
                            (alt_app_id, alt_tx),
                            database=alt_div_db,
                        )
                        if div_confirm:
                            state.reconciliation_result["alt_success_tx"] = alt_tx
                            trail.append(
                                f"This tx failed but user succeeded via {alt_tx}"
                            )
                            break

                return state

            trail.append("(Status: Success)")
            state.add_log("pg_payments status=1 (Success)")

            cuid = pg_payment.get("client_unique_id", "") or ""
            pg_attempt_count = 0
            if cuid:
                attempt_rows = query_mysql_many(
                    "SELECT id, status FROM pg_payments WHERE client_unique_id = %s",
                    (cuid,),
                    database=settings.PG_SERVICE_DB_NAME,
                )
                pg_attempt_count = len(attempt_rows)
                pg_has_success = any(r.get("status") == 1 for r in attempt_rows)
                state.reconciliation_result["pg_attempt_count"] = pg_attempt_count
                state.reconciliation_result["pg_has_success_status"] = pg_has_success
                trail.append(
                    f"Found {pg_attempt_count} record(s) for client_unique_id={cuid!r}"
                )

            division_id, application_id, divisional_db_name = parse_client_unique_id(cuid)
            pay_id = None
            if cuid:
                parts = cuid.split("#")
                if len(parts) >= 4:
                    pay_id = parts[3]

            state.reconciliation_result["division_id"] = division_id
            state.reconciliation_result["application_id"] = application_id
            state.reconciliation_result["divisional_db_name"] = divisional_db_name
            state.reconciliation_result["pay_id"] = pay_id

            pg_amount = to_float(pg_payment.get("amount"))
            if pg_amount is not None and abs(pg_amount - COURT_FEE_AMOUNT) < 0.01:
                state.reconciliation_result["is_court_fee"] = True
                state.add_log("Court fee (20 TK) detected — checking court_fee_details")

                if not application_id:
                    trail.append("Court fee 20 TK but no application_id parsed")
                    return state

                court_fee_row = query_mysql_one(
                    "SELECT id, status FROM court_fee_details WHERE id = %s LIMIT 1",
                    (application_id,),
                    database=settings.COURT_FEE_DB_NAME,
                )
                state.reconciliation_result["court_fee_row"] = court_fee_row
                if court_fee_row:
                    trail.append(
                        f"court_fee_details id={application_id} status={court_fee_row.get('status')}"
                    )
                else:
                    trail.append(f"court_fee_details no row for id={application_id}")
                return state

            if pay_id:
                divisional_rows = query_mysql_many(
                    """
                    SELECT id, application_id, transaction_id, amount, request_date, status
                    FROM payments WHERE id = %s ORDER BY request_date ASC
                    """,
                    (pay_id,),
                    database=divisional_db_name,
                )
                pg_txn_id = pg_payment.get("transaction_id", "")
                divisional_payment = next(
                    (
                        r for r in divisional_rows
                        if str(r.get("transaction_id", "")).upper() == pg_txn_id.upper()
                    ),
                    None,
                )
                state.reconciliation_result["divisional_rows"] = divisional_rows
                state.reconciliation_result["divisional_payment"] = divisional_payment

                if divisional_payment:
                    state.reconciliation_result["divisional_status"] = divisional_payment.get("status")
                    trail.append(
                        f"Found in {divisional_db_name}.payments "
                        f"(status={divisional_payment.get('status')})"
                    )
                elif divisional_rows:
                    trail.append(
                        f"Found {len(divisional_rows)} rows in {divisional_db_name}.payments "
                        f"but none matched txn_id {pg_txn_id}"
                    )
                else:
                    trail.append(
                        f"No row in {divisional_db_name}.payments for pay_id={pay_id}"
                    )
            else:
                state.add_log("No pay_id in client_unique_id — skipping divisional check")
                trail.append("Divisional DB check skipped — no pay_id")

            return state

        except Exception as e:
            state.add_error(f"ReconciliationAgent error: {str(e)}")
            logger.error("ReconciliationAgent error: %s", e)
            return state
