"""Transaction reconciliation against pg_service + divisional databases."""

import logging
from typing import Dict, List

import mysql.connector

from app.api.schemas import ReconcileTransactionResponse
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


def reconcile_transaction(
    transaction_id: str, mutation_invoice_no: str
) -> ReconcileTransactionResponse:
    """
    Run the full PDF-defined reconciliation flow:
    Step 1: pg_service.challan
    Step 2: pg_service.pg_payments
    Step 3: divisional DB payments (or court_fee_details for 20 TK)
    Step 4: pg_payments_history fallback
    """
    tx_id = transaction_id
    invoice_no = mutation_invoice_no

    logger.info(
        "[reconcile-transaction] Request | transaction_id=%s | mutation_invoice_no=%s",
        tx_id, invoice_no,
    )

    trail: list[str] = []

    def _build_response(
        status: str, source: str, trail_steps: list[str], manual_review: bool = False,
    ) -> ReconcileTransactionResponse:
        steps = list(trail_steps)
        if manual_review:
            steps.append("Requires manual review.")
        message = " -> ".join(steps)
        logger.info(
            "[reconcile-transaction] Decision | tx=%s | status=%s | msg=%s",
            tx_id, status, message,
        )
        return ReconcileTransactionResponse(
            transaction_id=tx_id,
            mutation_invoice_no=invoice_no,
            status=status,
            reconciliation_source=source,
            message=message,
        )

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
        trail.append("Found and verified directly in pg_service.challan")
        return _build_response(status="Success", source="pg_service.challan", trail_steps=trail)

    trail.append("Not in pg_service.challan")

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
        history_found = find_in_history(invoice_no)
        if history_found:
            trail.append(
                "Found in pg_payments_history "
                "(payment was processed but no active pg_payments record — possible refund or duplicate)"
            )
            return _build_response(status="Failed", source="not_found", trail_steps=trail)

        trail.append("Not in pg_payments_history — no record found in any table")
        if invoice_no and len(str(invoice_no).strip()) > 10:
            trail.append("LSG BKash payment so hold on")
            return _build_response(status="Hold", source="not_found", trail_steps=trail, manual_review=True)
        return _build_response(status="Failed", source="not_found", trail_steps=trail)

    pg_tx_id = pg_payment.get("transaction_id")
    pg_status = pg_payment.get("status")
    cuid = pg_payment.get("client_unique_id") or ""

    if pg_tx_id and pg_tx_id != tx_id and pg_tx_id != invoice_no:
        trail.append(
            f"Found in pg_payments but Transaction ID mismatch "
            f"(expected {tx_id!r}, pg_payments has {pg_tx_id!r})"
        )
        return _build_response(status="Hold", source="pg_service.pg_payments", trail_steps=trail, manual_review=True)

    if pg_status != 1:
        STATUS_LABELS = {0: "Pending", 2: "Processing", -1: "Failed", -2: "Reversed"}
        label = STATUS_LABELS.get(pg_status, f"Status={pg_status}")
        trail.append(
            f"Found in pg_payments but payment status is not Success ({label}) — "
            "payment was not completed successfully"
        )
        alt_success_tx_id: str | None = None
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
                    alt_success_tx_id = alt_tx
                    break
        if alt_success_tx_id:
            trail.append(
                f"This transaction ({tx_id!r}) is Failed, but the user already "
                f"succeeded using another transaction ({alt_success_tx_id!r}) which is "
                "confirmed in both pg_payments and the divisional DB."
            )
        return _build_response(status="Failed", source="pg_service.pg_payments", trail_steps=trail)

    trail.append("Found in pg_payments (Status: Success)")

    pg_has_success_status = True
    pg_attempt_count = 0
    if cuid:
        attempt_rows = query_mysql_many(
            "SELECT id, status FROM pg_payments WHERE client_unique_id = %s",
            (cuid,),
            database=settings.PG_SERVICE_DB_NAME,
        )
        pg_attempt_count = len(attempt_rows)
        pg_has_success_status = any(r.get("status") == 1 for r in attempt_rows)
        trail.append(
            f"Found {pg_attempt_count} record(s) in pg_payments for "
            f"client_unique_id={cuid!r}"
        )

    division_id, application_id, divisional_db_name = parse_client_unique_id(cuid)
    pay_id = None
    if cuid:
        parts = cuid.split("#")
        if len(parts) >= 4:
            pay_id = parts[3]

    pg_amount = to_float(pg_payment.get("amount"))
    if pg_amount is not None and abs(pg_amount - COURT_FEE_AMOUNT) < 0.01:
        if not application_id:
            trail.append(
                "Court fee payment (20 TK) detected but application_id could not be parsed "
                "from client_unique_id — cannot verify in mutationpublic_ext.court_fee_details"
            )
            return _build_response(
                status="Hold", source="mutationpublic_ext.court_fee_details",
                trail_steps=trail, manual_review=True,
            )
        court_fee_row = query_mysql_one(
            "SELECT id, status FROM court_fee_details WHERE id = %s LIMIT 1",
            (application_id,),
            database=settings.COURT_FEE_DB_NAME,
        )
        if court_fee_row and court_fee_row.get("status") in (1, 2):
            trail.append(
                f"Court fee payment (20 TK): Found in mutationpublic_ext.court_fee_details "
                f"(id={application_id}, status={court_fee_row.get('status')}) — Success"
            )
            return _build_response(
                status="Success", source="mutationpublic_ext.court_fee_details", trail_steps=trail,
            )
        if court_fee_row:
            court_status = court_fee_row.get("status")
            trail.append(
                f"Court fee payment (20 TK): Found in mutationpublic_ext.court_fee_details "
                f"(id={application_id}) but status={court_status!r} is not Success (expected 1 or 2)"
            )
        else:
            trail.append(
                f"Court fee payment (20 TK): Not found in mutationpublic_ext.court_fee_details "
                f"(id={application_id})"
            )
        return _build_response(
            status="Failed", source="mutationpublic_ext.court_fee_details", trail_steps=trail,
        )

    divisional_rows: List[Dict] = []
    divisional_payment: Dict | None = None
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

    if not divisional_payment:
        if divisional_rows and pg_attempt_count == 1 and pg_has_success_status:
            trail[-1] += (
                " However, pg_payments shows only 1 payment attempt for this "
                "application and it is a Success."
            )
            return _build_response(
                status="Hold", source="divisional_db.payments",
                trail_steps=trail, manual_review=True,
            )
        if divisional_rows:
            fetched_status = divisional_rows[0].get("status")
            trail.append(
                f"Found {len(divisional_rows)} record(s) in {divisional_db_name}.payments "
                f"for divisional payment table _id={pay_id}, but none matched "
                f"transaction_id='{pg_payment.get('transaction_id')}' & status = {fetched_status}"
            )
            return _build_response(status="Failed", source="divisional_db.payments", trail_steps=trail)
        elif pay_id:
            trail.append(
                f"Not found in {divisional_db_name}.payments (id={pay_id}) — "
                "possible data sync issue"
            )
        else:
            trail.append("Divisional DB check skipped — pay_id missing from client_unique_id")
        return _build_response(
            status="Hold", source="divisional_db.payments",
            trail_steps=trail, manual_review=True,
        )

    divisional_status = divisional_payment.get("status")
    if divisional_status == 1:
        trail.append(
            f"Found in {divisional_db_name}.payments "
            f"(Transaction ID OK, Status: 1) — Success"
        )
        return _build_response(status="Success", source="divisional_db.payments", trail_steps=trail)
    else:
        trail.append(
            f"Found in {divisional_db_name}.payments (Transaction ID OK) "
            f"but Status is {divisional_status} (expected 1) — Failed"
        )
        return _build_response(status="Failed", source="divisional_db.payments", trail_steps=trail)
