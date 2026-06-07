"""
FastAPI routes for email processing
"""

import os
import html
import logging
import re
import threading
import time
from datetime import datetime
from typing import Dict, List

import pandas as pd
from app.utils.excel_parser import extract_rows_from_excel, is_excel_attachment

import mysql.connector
from mysql.connector import pooling
from mysql.connector.errors import InterfaceError, OperationalError
from fastapi import APIRouter, HTTPException, Depends, Query
from app.api.schemas import (
    ComplaintEmailResponse,
    ComplaintTransactionResponse,
    FullPipelineEmailResponse,
    FullPipelineRequest,
    FullPipelineResponse,
    FullPipelineTransactionResponse,
    ProcessEmailRequest,
    ProcessingResultResponse,
    ReconciliationLogResponse,
    TaskStatusResponse,
    StatisticsResponse,
    HealthCheckResponse,
    UnreadComplaintFetchResponse,
    ReconcileTransactionRequest,
    ReconcileTransactionResponse,
)
from app.workflows.orchestration import run_workflow_sync
from app.services.email_ingest import EmailIngestService
from app.services.email_send import EmailSendService
from app.services.tasks import process_email_task, fetch_and_process_emails_task
from app.services.celery_app import celery_app
from app.db.queries import ReconciliationQueries, PaymentQueries
from app.db.connection import DatabasePool
from app.utils.config import get_settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["email-processing"])
settings = get_settings()

MUTATION_KEYWORDS = [
    "mutation",
    "e-mutation",
    "e namjari",
    "e-namjari",
    "ministry of land",
    "merchant payment",
    "dispute",
    "complaint",
    "bill information not updated",
]

# Division ID → MySQL database name mapping (from client_unique_id field)
# Names must match the actual database names on the MySQL servers.
DIVISION_DB_MAP: dict[str, str] = {
    "1": "mutation_barisal",  # Cluster 2 (172.16.46.169)
    "2": "mutation_chottogram",  # Cluster 2 (172.16.46.169)
    "3": "mutation_dhaka",  # Cluster 1 (172.16.46.165)
    "4": "mutation_khulna",  # Cluster 2 (172.16.46.169)
    "5": "mutation_rajshahi",  # Cluster 1 (172.16.46.165)
    "6": "mutation_rangpur",  # Cluster 1 (172.16.46.165)
    "7": "mutation_sylhet",  # Cluster 1 (172.16.46.165)
    "8": "mutation_mymensingh",  # Cluster 2 (172.16.46.169)
}

# Databases that live on Cluster 2 (172.16.46.169)
CLUSTER2_DIVISIONAL_DBS: set[str] = {
    "mutation_barisal",
    "mutation_chottogram",
    "mutation_khulna",
    "mutation_mymensingh",
}

# Court fee payment amount (TK). Payments of exactly this amount are verified
# against mutationpublic_ext.court_fee_details (Cluster 4, 172.16.49.230)
# instead of the divisional payments table.
COURT_FEE_AMOUNT = 20.0


def _get_divisional_db_name(division_id: str | None) -> str:
    """Return the MySQL database name for a given division_id string."""
    if division_id and division_id in DIVISION_DB_MAP:
        return DIVISION_DB_MAP[division_id]
    # Fallback to whatever is configured in .env
    return settings.DIVISIONAL_DB_NAME


def _clean_html_cell(raw: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def _normalize_header(header: str) -> str:
    return re.sub(r"\s+", " ", header.strip().lower())


def _canonical_key(text: str) -> str:
    """Normalize header/value keys for robust matching across formats.

    Examples:
    - TXN_ID -> txnid
    - TransactionID -> transactionid
    - Transaction Date & Time -> transactiondatetime
    """
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _extract_rows_from_html_table(body: str) -> List[Dict[str, str]]:
    """
    Extract all data rows from any HTML table in the email body that looks like
    a payment complaint table.

    Supports forwarded emails (multiple tables) and all gateways:
    - Nagad  : TXN_ID, TXN_Amount, ...
    - bKash  : TransactionID, Transaction Amount, ...
    - Upay   : Trx ID, Merchant Trx ID, From Wallet, ...
    - Ekpay  : Transaction ID, Merchant Trx ID, ...
    """
    # Keywords that identify a payment table header
    HEADER_KEYWORDS = (
        "txn",
        "transaction",
        "trx",
        "wallet",
        "merchant",
        "ticket",
        "amount",
    )

    def _is_payment_header(cells: List[str]) -> bool:
        joined = " ".join(_normalize_header(c) for c in cells)
        return any(kw in joined for kw in HEADER_KEYWORDS)

    # Collect ALL <table>...</table> blocks first; fall back to all <tr> if none
    table_blocks = re.findall(
        r"<table[^>]*>.*?</table>", body, flags=re.IGNORECASE | re.DOTALL
    )
    if not table_blocks:
        table_blocks = [body]  # treat whole body as one block

    all_rows: List[Dict[str, str]] = []

    for block in table_blocks:
        tr_matches = re.findall(
            r"<tr[^>]*>(.*?)</tr>", block, flags=re.IGNORECASE | re.DOTALL
        )
        if not tr_matches:
            continue

        table_rows = []
        for tr in tr_matches:
            cells = re.findall(
                r"<t[dh][^>]*>(.*?)</t[dh]>", tr, flags=re.IGNORECASE | re.DOTALL
            )
            cleaned = [_clean_html_cell(c) for c in cells]
            cleaned = [c for c in cleaned if c]
            if cleaned:
                table_rows.append(cleaned)

        if len(table_rows) < 2:
            continue

        # Find the first row that looks like a payment header
        header_idx = None
        for idx, candidate in enumerate(table_rows):
            if _is_payment_header(candidate):
                header_idx = idx
                break

        if header_idx is None:
            continue  # this table has no recognisable payment header

        headers = table_rows[header_idx]
        data_rows = table_rows[header_idx + 1 :]

        for row in data_rows:
            if len(row) < 2:
                continue
            mapped = {}
            for i, value in enumerate(row):
                key = headers[i] if i < len(headers) else f"col_{i + 1}"
                mapped[key] = value
            all_rows.append(mapped)

    return all_rows


def _pick_value(source_fields: Dict[str, str], aliases: List[str]) -> str:
    """
    Find a value in source_fields by matching column headers against aliases.

    Matching rule: alias must be a substring of the normalized column header
    (i.e. alias in key_norm). We intentionally do NOT use key_norm in alias,
    because that causes false positives — e.g. 'trxid' matching the alias
    'merchanttrxid', which is a completely different column.
    """
    alias_keys = [_canonical_key(a) for a in aliases]
    for key, value in source_fields.items():
        key_norm = _canonical_key(key)
        if any(alias and alias in key_norm for alias in alias_keys):
            return value
    return ""


def _extract_email_address(raw_sender: str) -> str:
    match = re.search(
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", raw_sender or ""
    )
    return match.group(0).lower() if match else (raw_sender or "").strip().lower()


def _detect_gateway(sender: str, subject: str, body: str) -> str:
    probe = f"{sender} {subject} {body}".lower()
    if "@nagad" in probe or "nagad" in probe:
        return "Nagad"
    if "@upay" in probe or "upay" in probe:
        return "Upay"
    if "@bkash" in probe or "bkash" in probe:
        return "bKash"
    return "Unknown"


def _to_complaint_transaction(
    source_fields: Dict[str, str], gateway: str
) -> ComplaintTransactionResponse:
    common_ticket_aliases = ["ticket id", "ticketid", "ticket"]

    field_map = {
        "bkash": {
            "transaction_id": ["transactionid", "transaction id", "txn id", "trx id"],
            "invoice": [
                "merchant invoice number",
                "merchant invoice",
                "invoice no",
                "invoice",
            ],
            "date": [
                "transaction date and time",
                "transaction date & time",
                "transaction date",
                "date",
            ],
            "amount": ["transaction amount", "amount", "txn amount"],
        },
        "nagad": {
            "transaction_id": [
                "txn_id",
                "txn id",
                "transactionid",
                "transaction id",
                "trx id",
            ],
            "invoice": [
                "ref_1",
                "ref 1",
                "merchant invoice number",
                "merchant invoice",
                "invoice",
            ],
            "date": [
                "transaction_date & time",
                "transaction date & time",
                "transaction date and time",
                "date",
            ],
            "amount": ["txn_amount", "txn amount", "transaction amount", "amount"],
        },
        "upay": {
            # Upay columns: Trx ID | Merchant Trx ID | ...
            # Trx ID        = Upay's own transaction reference → transaction_id
            # Merchant Trx ID = pg_service pay_unique_id → invoice/pay_unique_id
            "transaction_id": [
                "trx id",  # matches 'Trx ID' exactly
                "txn id",
                "transaction id",
            ],
            "invoice": [
                "merchant trx id",  # matches 'Merchant Trx ID'
                "merchant trxid",
                "merchant transaction id",
                "merchant invoice number",
            ],
            "date": [
                "completed at",
                "date",
                "transaction date",
                "transaction date and time",
            ],
            "amount": ["amount", "txn amount", "transaction amount"],
        },
        "ekpay": {
            "transaction_id": ["transaction id", "txn id", "trx id", "merchant trx id"],
            "invoice": [
                "invoice",
                "invoice no",
                "merchant invoice",
                "merchant invoice number",
                "ref_1",
            ],
            "date": ["date", "transaction date", "transaction date and time"],
            "amount": ["amount", "txn amount", "transaction amount"],
        },
        "unknown": {
            "transaction_id": [
                "txn id",
                "txn_id",
                "transaction id",
                "transactionid",
                "trx id",
            ],
            "invoice": [
                "merchant invoice number",
                "merchant invoice",
                "merchant trx id",
                "ref_1",
                "invoice no",
            ],
            "date": [
                "transaction date and time",
                "transaction date & time",
                "transaction_date & time",
                "date",
            ],
            "amount": ["amount", "txn amount", "txn_amount", "transaction amount"],
        },
    }

    gateway_key = (gateway or "unknown").lower()
    alias = field_map.get(gateway_key, field_map["unknown"])

    ticket_id = _pick_value(source_fields, common_ticket_aliases)
    tx_id = _pick_value(source_fields, alias["transaction_id"])
    merchant_invoice = _pick_value(source_fields, alias["invoice"])
    ref_1 = _pick_value(source_fields, ["ref_1", "ref 1", "ref1"])
    amount_text = _pick_value(source_fields, alias["amount"])
    dt = _pick_value(source_fields, alias["date"])
    payee_mobile_no = _pick_value(
        source_fields,
        [
            "payee mobile_no",
            "payee mobile no",
            "payee mobile",
            "mobile_no",
            "mobile no",
            "account_no",
            "account no",
            "from",
        ],
    )
    merchant_name = _pick_value(
        source_fields,
        ["merchant name", "merchant_name", "biller name", "biller_name"],
    )
    merchant_no = _pick_value(
        source_fields,
        ["merchant no", "merchant_no", "merchant number", "merchant no."],
    )
    reconciled_status = _pick_value(
        source_fields,
        ["reconciled status", "reconciled_status", "status"],
    )
    claim_type = _pick_value(
        source_fields,
        ["claim type", "claim_type", "sub category", "sub_category", "remarks"],
    )
    amount_val = None
    if amount_text:
        match = re.search(r"\d+(?:\.\d+)?", amount_text.replace(",", ""))
        if match:
            try:
                amount_val = float(match.group(0))
            except ValueError:
                amount_val = None

    return ComplaintTransactionResponse(
        ticket_id=ticket_id or None,
        transaction_id=tx_id or None,
        mutation_invoice_no=merchant_invoice or ref_1 or None,
        amount=amount_val,
        date=dt or None,
        payee_mobile_no=payee_mobile_no or None,
        merchant_name=merchant_name or None,
        merchant_no=merchant_no or None,
        ref_1=ref_1 or None,
        reconciled_status=reconciled_status or None,
        claim_type=claim_type or None,
    )


def _find_keyword_hits(text: str) -> List[str]:
    text_norm = text.lower()
    return [kw for kw in MUTATION_KEYWORDS if kw in text_norm]


def _get_divisional_cluster_params(db_name: str) -> tuple:
    """
    Return (host, port, user, password) for a divisional database.

    Cluster 1 (172.16.46.165): Dhaka, Rajshahi, Rangpur, Sylhet
    Cluster 2 (172.16.46.169): Barisal, Chottogram, Khulna, Mymensingh
    """
    if db_name in CLUSTER2_DIVISIONAL_DBS:
        return (
            settings.CLUSTER2_DB_HOST,
            int(settings.CLUSTER2_DB_PORT or 3306),
            settings.CLUSTER2_DB_USER,
            settings.CLUSTER2_DB_PASSWORD,
        )
    # Default: Cluster 1
    return (
        settings.DIVISIONAL_DB_HOST,
        int(settings.DIVISIONAL_DB_PORT or 3306),
        settings.DIVISIONAL_DB_USER,
        settings.DIVISIONAL_DB_PASSWORD,
    )


# ──────────────────────────────────────────────────────────────────────
# MySQL connection pool + retry helpers
# ──────────────────────────────────────────────────────────────────────
# One pool per logical (host, port, user, database) tuple, lazily created
# and shared across requests. A single reconciliation pipeline can issue
# hundreds of queries; opening a fresh TCP+handshake per query floods the
# MySQL server (and any upstream firewall/NAT) and is the root cause of
# `Lost connection to MySQL server at 'reading initial communication packet'`.

_POOL_REGISTRY: Dict[str, "pooling.MySQLConnectionPool"] = {}
_POOL_LOCK = threading.Lock()
_POOL_SIZE = 8

# MySQL client error codes that are safe to retry on a fresh connection.
#   2013 = CR_SERVER_LOST      (server has gone away / connection lost)
#   2003 = CR_CONN_HOST_ERROR  (can't connect to server)
#   1040 = ER_CON_COUNT_ERROR  (too many connections)
# InterfaceError is always retried — it means the underlying socket died.
_RETRYABLE_ERRNOS = {2013, 2003, 1040}
_RETRY_BACKOFF_SECS = (0.5, 1.0, 2.0)  # 3 retries total: 0.5s, 1s, 2s


def _resolve_mysql_target(database: str) -> tuple:
    """Return (host, port, user, password) for the given logical database name."""
    if database == settings.PG_SERVICE_DB_NAME:
        return (
            settings.PG_SERVICE_DB_HOST,
            int(settings.PG_SERVICE_DB_PORT or 3306),
            settings.PG_SERVICE_DB_USER,
            settings.PG_SERVICE_DB_PASSWORD,
        )
    if database == settings.COURT_FEE_DB_NAME:
        return (
            settings.COURT_FEE_DB_HOST,
            int(settings.COURT_FEE_DB_PORT or 3306),
            settings.COURT_FEE_DB_USER,
            settings.COURT_FEE_DB_PASSWORD,
        )
    if database and database.startswith("mutation_"):
        return _get_divisional_cluster_params(database)
    raise ValueError(f"[mysql] Unknown database routing for: {database!r}")


def _safe_pool_name(host: str, port: int, user: str, database: str) -> str:
    """
    Return a pool name that satisfies mysql.connector's validator.

    The connector only allows letters, digits, underscores and periods in
    pool names — it rejects ':' and '@' (and any other punctuation). Since
    our registry key embeds host/port/user/database, we sanitize the user
    string and join the parts with underscores.
    """
    safe_user = re.sub(r"[^A-Za-z0-9_.]", "_", user or "user")
    safe_db = re.sub(r"[^A-Za-z0-9_.]", "_", database or "db")
    return f"pool_{host}_{port}_{safe_user}_{safe_db}"


def _get_pool(host: str, port: int, user: str, password: str, database: str):
    """Return a process-wide pool, creating it on first use.

    Pool creation is wrapped in _execute_with_retry so a transient
    OperationalError/DatabaseError raised while add_connection() opens the
    first socket (e.g. 2013 "reading initial communication packet") gets
    retried with backoff instead of crashing the per-tx loop.
    """
    key = f"{host}:{port}:{user}@{database}"
    pool = _POOL_REGISTRY.get(key)
    if pool is not None:
        return pool
    with _POOL_LOCK:
        pool = _POOL_REGISTRY.get(key)
        if pool is not None:
            return pool
        logger.info(
            "[mysql] Creating pool | host=%s | port=%s | db=%s | size=%d",
            host, port, database, _POOL_SIZE,
        )

        def _create():
            return pooling.MySQLConnectionPool(
                pool_name=_safe_pool_name(host, port, user, database),
                pool_size=_POOL_SIZE,
                pool_reset_session=True,
                host=host,
                port=port,
                user=user,
                password=password,
                database=database,
                connection_timeout=10,
            )

        pool = _execute_with_retry(_create, label=f"pool-init|{database}")
        _POOL_REGISTRY[key] = pool
        return pool


def _execute_with_retry(execute_fn, label: str):
    """Run `execute_fn` with bounded retry on transient connection errors."""
    delays = (0.0,) + _RETRY_BACKOFF_SECS  # first attempt has no delay
    last_exc: Exception | None = None
    for attempt, sleep_s in enumerate(delays, start=1):
        if sleep_s:
            time.sleep(sleep_s)
        try:
            return execute_fn()
        except (OperationalError, InterfaceError) as exc:
            errno = getattr(exc, "errno", None)
            retryable = isinstance(exc, InterfaceError) or errno in _RETRYABLE_ERRNOS
            if not retryable:
                raise
            last_exc = exc
            logger.warning(
                "[mysql] %s transient error (attempt %d/%d) | errno=%s | %s",
                label, attempt, len(delays), errno, exc,
            )
    assert last_exc is not None  # unreachable: loop only exits via return/raise
    raise last_exc


def _query_mysql_one(
    query: str, params: tuple = (), database: str | None = None
) -> Dict | None:
    """
    Execute a single-row SELECT against the appropriate MySQL cluster.

    Routing:
      - pg_service   → PG_SERVICE_DB_* credentials (172.16.46.174)
      - mutation_*   → Cluster 1 or Cluster 2 based on CLUSTER2_DIVISIONAL_DBS
    """
    host, port, user, password = _resolve_mysql_target(database)
    pool = _get_pool(host, port, user, password, database)

    def _run() -> Dict | None:
        conn = pool.get_connection()
        cursor = None
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute(query, params)
            return cursor.fetchone()
        finally:
            if cursor is not None:
                cursor.close()
            try:
                conn.close()  # returns connection to pool
            except Exception:
                pass

    return _execute_with_retry(_run, label=f"one|{database}")


def _query_mysql_many(
    query: str, params: tuple = (), database: str | None = None
) -> List[Dict]:
    """
    Execute a multi-row SELECT against the appropriate MySQL cluster.
    Returns a list of row dicts (empty list if none found).

    Routing is identical to _query_mysql_one.
    """
    host, port, user, password = _resolve_mysql_target(database)
    pool = _get_pool(host, port, user, password, database)

    def _run() -> List[Dict]:
        conn = pool.get_connection()
        cursor = None
        try:
            cursor = conn.cursor(dictionary=True)
            cursor.execute(query, params)
            return cursor.fetchall() or []
        finally:
            if cursor is not None:
                cursor.close()
            try:
                conn.close()  # returns connection to pool
            except Exception:
                pass

    return _execute_with_retry(_run, label=f"many|{database}")


def _find_best_divisional_match(rows: List[Dict], pg_created_at) -> Dict | None:
    """
    From a list of divisional payments rows (all sharing the same application_id),
    return the single row whose request_date is CLOSEST to pg_payments.created_at.

    Selection priority:
      1. Exact calendar-date match  (request_date.date() == pg_created_at.date())
      2. Minimum absolute time-delta among all rows  (nearest timestamp)
      3. If none have a parseable date, fall back to the first row.

    This fixes the LIMIT 1 bug where the system blindly picked the oldest row
    instead of the one that actually corresponds to the disputed transaction.
    """
    if not rows:
        return None
    if not pg_created_at:
        return rows[0]  # no reference date available – keep original fallback

    if isinstance(pg_created_at, datetime):
        pg_dt = pg_created_at
    else:
        try:
            pg_dt = datetime.fromisoformat(str(pg_created_at))
        except ValueError:
            return rows[0]

    best_row = None
    best_delta = None  # timedelta

    for row in rows:
        rd = row.get("request_date")
        if not rd:
            continue
        if isinstance(rd, datetime):
            div_dt = rd
        else:
            try:
                div_dt = datetime.fromisoformat(str(rd))
            except ValueError:
                continue

        delta = abs((pg_dt - div_dt).total_seconds())
        if best_delta is None or delta < best_delta:
            best_delta = delta
            best_row = row

    return best_row if best_row is not None else rows[0]


def _parse_client_unique_id(
    client_unique_id: str,
) -> tuple[str | None, str | None, str]:
    """
    Parse client_unique_id in format {sys}#{division_id}#{application_id}#{pay_id}
    Returns (division_id, application_id, divisional_db_name).
    """
    if not client_unique_id:
        return None, None, settings.DIVISIONAL_DB_NAME
    parts = client_unique_id.split("#")
    if len(parts) < 3:
        return None, None, settings.DIVISIONAL_DB_NAME
    division_id = parts[1]
    application_id = parts[2]
    db_name = _get_divisional_db_name(division_id)
    return division_id, application_id, db_name


def _to_float(value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _amount_matches(input_amount: float | None, db_amount) -> bool:
    if input_amount is None:
        return False
    db_val = _to_float(db_amount)
    if db_val is None:
        return False
    return abs(float(input_amount) - db_val) < 0.01


def _date_matches(pg_created_at, divisional_request_date) -> bool:
    if not pg_created_at or not divisional_request_date:
        return False

    if isinstance(pg_created_at, datetime):
        pg_date = pg_created_at.date()
    else:
        try:
            pg_date = datetime.fromisoformat(str(pg_created_at)).date()
        except ValueError:
            return False

    if isinstance(divisional_request_date, datetime):
        div_date = divisional_request_date.date()
    else:
        try:
            div_date = datetime.fromisoformat(str(divisional_request_date)).date()
        except ValueError:
            return False

    return pg_date == div_date


def _find_in_history(invoice_no: str) -> bool:
    # Best-effort cross-match in history table for failure explanation.
    mysql_queries = [
        (
            "SELECT 1 AS found FROM pg_payments_history WHERE pay_unique_id = %s LIMIT 1",
            (invoice_no,),
        )
    ]

    if invoice_no.isdigit() and len(invoice_no) > 2:
        mysql_queries.append(
            (
                "SELECT 1 AS found FROM pg_payments_history WHERE pg_payments_id = %s LIMIT 1",
                (invoice_no[:-2],),
            )
        )

    try:
        for query, params in mysql_queries:
            try:
                row = _query_mysql_one(
                    query,
                    params,
                    database=settings.PG_SERVICE_DB_NAME,
                )
                if row:
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return False


def _extract_transaction_items(
    email_data: Dict,
) -> tuple[str, str, str, List[ComplaintTransactionResponse], List[Dict[str, str]]]:
    """
    Returns (sender, subject, gateway, tx_rows, raw_rows) where raw_rows preserves
    the original column names from the email's HTML table or Excel attachment
    (1-to-1 with tx_rows).

    Priority:
      1. Rows found in Excel attachments (bKash/Nagad reconciliation sheets)
      2. Rows found in the HTML body table (complaint emails)
    If both sources yield rows, Excel attachment rows take precedence.
    """
    subject = email_data.get("subject", "") or ""
    body = email_data.get("body", "") or ""
    raw_from = email_data.get("from", "") or ""
    sender = _extract_email_address(raw_from)
    gateway = _detect_gateway(sender, subject, body)

    # --- Source 1: Excel attachments ------------------------------------------
    all_raw_rows: List[Dict[str, str]] = []
    for attachment in email_data.get("attachments", []):
        filename = attachment.get("filename", "")
        filepath = attachment.get("path", "")
        if not is_excel_attachment(filename) or not filepath:
            continue
        excel_rows = extract_rows_from_excel(filepath)
        if excel_rows:
            logger.info(
                "[extract-items] Excel attachment used | file=%s | rows=%s",
                filename,
                len(excel_rows),
            )
            all_raw_rows.extend(excel_rows)

    # --- Source 2: HTML body table (fallback if no Excel rows found) -----------
    if not all_raw_rows:
        all_raw_rows = _extract_rows_from_html_table(body)

    pairs = [(row, _to_complaint_transaction(row, gateway)) for row in all_raw_rows]
    # Keep only pairs that have at least one recognisable field
    valid_pairs = [
        (raw, tx)
        for raw, tx in pairs
        if tx.transaction_id or tx.mutation_invoice_no or tx.amount is not None
    ]
    if valid_pairs:
        raw_rows = [p[0] for p in valid_pairs]
        tx_rows = [p[1] for p in valid_pairs]
    else:
        raw_rows, tx_rows = [], []
    return sender, subject, gateway, tx_rows, raw_rows


def _reconcile_transaction(
    transaction_id: str, mutation_invoice_no: str
) -> ReconcileTransactionResponse:
    """Run the transaction reconciliation rules and return the final decision.

    Strictly follows the Payment Reconciliation Process PDF:
      Step 1 : Check pg_service.challan (trns_req_id) → Success if found
      Step 2 : Check pg_service.pg_payments (pay_unique_id)
                  - Not found         → Step 4 (history), always Failed
                  - Found, status != 1 → Failed
                  - Found, status = 1  → Step 3
      Step 3 : Check divisional DB payments (application_id)
                  - Not found                      → Hold + manual review note
                  - Found, status -1 / 3           → Hold + manual review note
                  - Found, Amount+Date match        → Success
                  - Found, Amount/Date mismatch     → Hold + manual review note
      Step 4 : (fallback) Check pg_payments_history → always Failed

    Hold is used ONLY when human review is needed. All Hold remarks end with
    "Requires manual review."
    """
    tx_id = transaction_id
    invoice_no = mutation_invoice_no

    logger.info(
        "[reconcile-transaction] Request received | transaction_id=%s | mutation_invoice_no=%s",
        tx_id,
        invoice_no,
    )

    # Accumulates each checked step for the System Remarks trail
    trail: list[str] = []

    def _build_response(
        status: str,
        source: str,
        trail_steps: list[str],
        manual_review: bool = False,
    ) -> ReconcileTransactionResponse:
        steps = list(trail_steps)
        if manual_review:
            steps.append("Requires manual review.")
        message = " -> ".join(steps)  # ASCII arrow avoids Windows cp1252 issues
        logger.info(
            "[reconcile-transaction] Final decision | transaction_id=%s | status=%s | remarks=%s",
            tx_id,
            status,
            message,
        )
        return ReconcileTransactionResponse(
            transaction_id=tx_id,
            mutation_invoice_no=invoice_no,
            status=status,
            reconciliation_source=source,
            message=message,
        )

    # ── Step 1: pg_service.challan ─────────────────────────────────────
    logger.info(
        "[reconcile-transaction] Step 1 | Checking pg_service.challan for trns_req_id=%s",
        tx_id,
    )
    challan_row = _query_mysql_one(
        """
        SELECT trns_req_id
        FROM challan
        WHERE trns_req_id = %s
          AND challan_generation_status NOT IN (-50, 51, 50, -51, 99)
        LIMIT 1
        """,
        (tx_id,),
        database=settings.PG_SERVICE_DB_NAME,
    )
    logger.info(
        "[reconcile-transaction] Step 1 result | challan_row=%s",
        challan_row,
    )

    if challan_row:
        trail.append("Found and verified directly in pg_service.challan")
        return _build_response(
            status="Success", source="pg_service.challan", trail_steps=trail
        )

    trail.append("Not in pg_service.challan")

    # ── Step 2: pg_service.pg_payments ────────────────────────────────
    logger.info(
        "[reconcile-transaction] Step 2 | Checking pg_service.pg_payments for pay_unique_id=%s",
        invoice_no,
    )
    pg_payment = _query_mysql_one(
        """
        SELECT pay_unique_id, transaction_id, amount, created_at, status, client_unique_id
        FROM pg_payments
        WHERE pay_unique_id = %s
        LIMIT 1
        """,
        (invoice_no,),
        database=settings.PG_SERVICE_DB_NAME,
    )
    logger.info("[reconcile-transaction] Step 2 result | pg_payment=%s", pg_payment)

    if not pg_payment:
        trail.append("Not in pg_service.pg_payments")
        # ── Step 4: pg_payments_history fallback ──
        logger.info(
            "[reconcile-transaction] Step 4 | history check | invoice_no=%s", invoice_no
        )
        history_found = _find_in_history(invoice_no)
        logger.info(
            "[reconcile-transaction] Step 4 result | history_found=%s", history_found
        )
        if history_found:
            trail.append(
                "Found in pg_payments_history "
                "(payment was processed but no active pg_payments record — possible refund or duplicate)"
            )
            return _build_response(
                status="Failed", source="not_found", trail_steps=trail
            )
        else:
            trail.append("Not in pg_payments_history — no record found in any table")

            # --- New Rule: LSG BKash Payment Check ---
            # If the invoice number is more than 10 digits, keep it on Hold
            if invoice_no and len(str(invoice_no).strip()) > 10:
                trail.append("LSG BKash payment so hold on")
                return _build_response(
                    status="Hold",
                    source="not_found",
                    trail_steps=trail,
                    manual_review=True,
                )
            else:
                # If it is a regular 10-digit (or less) invoice, mark as Failed directly
                return _build_response(
                    status="Failed", source="not_found", trail_steps=trail
                )
    pg_tx_id = pg_payment.get("transaction_id")
    pg_status = pg_payment.get("status")
    cuid = pg_payment.get("client_unique_id") or ""

    # Transaction ID consistency check
    # Exception: Sometimes the system accidentally saves the invoice_no as the transaction_id.
    if pg_tx_id and pg_tx_id != tx_id and pg_tx_id != invoice_no:
        trail.append(
            f"Found in pg_payments but Transaction ID mismatch "
            f"(expected {tx_id!r}, pg_payments has {pg_tx_id!r})"
        )
        return _build_response(
            status="Hold",
            source="pg_service.pg_payments",
            trail_steps=trail,
            manual_review=True,
        )

    # PDF: status must be 1 (Success) to proceed.
    # Case 3: if this attempt failed, check whether the same client_unique_id has
    # another successful attempt that is also confirmed in the divisional DB.
    # If so, report Failed with a note that the user already succeeded via another tx.
    if pg_status != 1:
        STATUS_LABELS = {0: "Pending", 2: "Processing", -1: "Failed", -2: "Reversed"}
        label = STATUS_LABELS.get(pg_status, f"Status={pg_status}")
        trail.append(
            f"Found in pg_payments but payment status is not Success ({label}) — "
            "payment was not completed successfully"
        )

        # Case 3: look for another successful attempt for the same application.
        alt_success_tx_id: str | None = None
        if cuid:
            logger.info(
                "[reconcile-transaction] | checking other attempts | client_unique_id=%s",
                cuid,
            )
            other_success_rows = _query_mysql_many(
                """
                SELECT transaction_id, client_unique_id
                FROM pg_payments
                WHERE client_unique_id = %s
                  AND status = 1
                  AND transaction_id != %s
                """,
                (cuid, tx_id),
                database=settings.PG_SERVICE_DB_NAME,
            )
            logger.info(
                "[reconcile-transaction] | other successful pg_payments rows=%s",
                len(other_success_rows),
            )

            # For each alternative success, verify it also reached the divisional DB.
            for alt_row in other_success_rows:
                alt_tx = alt_row.get("transaction_id", "")
                if not alt_tx:
                    continue
                alt_cuid = alt_row.get("client_unique_id", "") or cuid
                _, alt_app_id, alt_div_db = _parse_client_unique_id(alt_cuid)
                if not alt_app_id:
                    continue
                div_confirm = _query_mysql_one(
                    """
                    SELECT transaction_id FROM payments
                    WHERE application_id = %s
                      AND transaction_id = %s
                    LIMIT 1
                    """,
                    (alt_app_id, alt_tx),
                    database=alt_div_db,
                )
                logger.info(
                    "[reconcile-transaction] | divisional check | alt_tx=%s | confirmed=%s",
                    alt_tx,
                    div_confirm is not None,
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
        return _build_response(
            status="Failed", source="pg_service.pg_payments", trail_steps=trail
        )

    trail.append("Found in pg_payments (Status: Success)")

# Step 2.1 & 2.2: Check success and count total attempts via client_unique_id
    pg_has_success_status = True
    pg_attempt_count = 0  # default 0
    
    if cuid:
        logger.info(
            "[reconcile-transaction] Step 2.1 & 2.2 | client_unique_id check | %s", cuid
        )
        
        attempt_rows = _query_mysql_many(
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
        
        logger.info(
            "[reconcile-transaction] Step 2.2 result | attempt_count=%s | pg_has_success_status=%s",
            pg_attempt_count,
            pg_has_success_status,
        )

    division_id, application_id, divisional_db_name = _parse_client_unique_id(cuid)
    logger.info(
        "[reconcile-transaction] Parsed client_unique_id | division_id=%s | application_id=%s | db=%s",
        division_id,
        application_id,
        divisional_db_name,
    )
    # ── Step 3 (court fee variant): mutationpublic_ext.court_fee_details ──────────
    # If the amount is exactly 20 TK, this is a court fee payment. Per the process
    # document, the authoritative source for court fees is the mutationpublic_ext
    # database (Cluster 4, 172.16.49.230). The divisional DB may or may not hold a
    # record for court fee payments and is NOT checked for this case.
    # Success condition: court_fee_details.status IN (1, 2).
    pg_amount = _to_float(pg_payment.get("amount"))
    if pg_amount is not None and abs(pg_amount - COURT_FEE_AMOUNT) < 0.01:
        logger.info(
            "[reconcile-transaction] Step 3 (court fee) | 20 TK payment | application_id=%s",
            application_id,
        )
        if not application_id:
            trail.append(
                "Court fee payment (20 TK) detected but application_id could not be parsed "
                "from client_unique_id — cannot verify in mutationpublic_ext.court_fee_details"
            )
            return _build_response(
                status="Hold",
                source="mutationpublic_ext.court_fee_details",
                trail_steps=trail,
                manual_review=True,
            )

        court_fee_row = _query_mysql_one(
            "SELECT id, status FROM court_fee_details WHERE id = %s LIMIT 1",
            (application_id,),
            database=settings.COURT_FEE_DB_NAME,
        )
        logger.info(
            "[reconcile-transaction] Step 3 (court fee) result | court_fee_row=%s",
            court_fee_row,
        )

        if court_fee_row and court_fee_row.get("status") in (1, 2):
            trail.append(
                f"Court fee payment (20 TK): Found in mutationpublic_ext.court_fee_details "
                f"(id={application_id}, status={court_fee_row.get('status')}) — Success"
            )
            return _build_response(
                status="Success",
                source="mutationpublic_ext.court_fee_details",
                trail_steps=trail,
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
            status="Failed",
            source="mutationpublic_ext.court_fee_details",
            trail_steps=trail,
        )

    # ── Step 3: Divisional DB payments ───────────────────────────────
    # Fetch ALL rows for this application_id (no LIMIT), then pick the row
    # whose request_date is closest to pg_payments.created_at.  This prevents
    # the previous LIMIT 1 bug that silently matched the wrong (oldest) row.
    divisional_rows: List[Dict] = []
    divisional_payment: Dict | None = None

    if application_id:
        logger.info(
            "[reconcile-transaction] Step 3 | divisional check | db=%s | application_id=%s",
            divisional_db_name,
            application_id,
        )
        divisional_rows = _query_mysql_many(
            """
            SELECT application_id, transaction_id, amount, request_date, status
            FROM payments
            WHERE application_id = %s
            ORDER BY request_date ASC
            """,
            (application_id,),
            database=divisional_db_name,
        )
        # Per PDF Step 3: verify that the exact transaction_id exists in the divisional DB.
        # PDF quote (translated): "Confirm whether the transaction was successful on that date
        # with that transaction ID and that payment ID."
        # A row carrying a different transaction_id is not a valid match — the PDF explicitly
        # states that a transaction successful under a different transaction ID is Failed.
        pg_txn_id = pg_payment.get("transaction_id", "")
        divisional_payment = next(
            (
                r
                for r in divisional_rows
                if str(r.get("transaction_id", "")).upper() == pg_txn_id.upper()
            ),
            None,
        )
        logger.info(
            "[reconcile-transaction] Step 3 result | rows_found=%s | txn_id_matched=%s | matched_row=%s",
            len(divisional_rows),
            divisional_payment is not None,
            divisional_payment,
        )
    else:
        logger.info(
            "[reconcile-transaction] Step 3 skipped | no application_id in client_unique_id"
        )

    if not divisional_payment:
        if divisional_rows:
            # Divisional records exist for this application but none carries the expected
            # transaction_id. Per PDF Step 3 this is normally Failed. However, Case 2
            # applies a softer rule: if this client_unique_id has only ONE payment attempt
            # in pg_payments AND that attempt is a Success, the mismatch is most likely a
            # server/API sync glitch (the transaction_id never propagated to the divisional
            # DB). In that case we hold for manual review instead of marking Failed.
            logger.info(
                "[reconcile-transaction] Case 2 check | client_unique_id=%s | attempt_count=%s",
                cuid,
                pg_attempt_count,
            )

            if pg_attempt_count == 1 and pg_has_success_status:

                # Case 2: Single attempt, PG Success, divisional transaction_id mismatch.
                # Very likely a sync glitch — hold for manual review instead of failing.
                trail.append(
                    f"Found {len(divisional_rows)} record(s) in {divisional_db_name}.payments "
                    f"for application_id={application_id}, but transaction_id "
                    f"{pg_payment.get('transaction_id')!r} did not match any divisional record. "
                    f"However, pg_payments shows only 1 payment attempt for this application "
                    f"(client_unique_id={cuid!r}) and it is a Success. "
                    "This is likely a server/API sync issue where the transaction_id was not "
                    "propagated to the divisional DB. Requires manual review ."
                )
                return _build_response(
                    status="Hold",
                    source="divisional_db.payments",
                    trail_steps=trail,
                    manual_review=True,
                )

            # Multiple attempts or PG status not confirmed — strict rule applies: Failed.
            trail.append(
                f"Found {len(divisional_rows)} record(s) in {divisional_db_name}.payments "
                f"for application_id={application_id}, but none matched "
                f"transaction_id={pg_payment.get('transaction_id')!r} "
                "transaction ID mismatch -> Status Failed"
            )
            return _build_response(
                status="Failed",
                source="divisional_db.payments",
                trail_steps=trail,
            )
        elif application_id:
            trail.append(
                f"Not found in {divisional_db_name}.payments (application_id={application_id}) — "
                "possible data sync issue"
            )
        else:
            trail.append(
                "Divisional DB check skipped — application_id missing from client_unique_id"
            )
        return _build_response(
            status="Hold",
            source="divisional_db.payments",
            trail_steps=trail,
            manual_review=True,
        )

    divisional_status = divisional_payment.get("status")
    amount_ok = _amount_matches(
        pg_payment.get("amount"), divisional_payment.get("amount")
    )
    date_ok = _date_matches(
        pg_payment.get("created_at"), divisional_payment.get("request_date")
    )

    logger.info(
        "[reconcile-transaction] Step 3 verification | amount_ok=%s | date_ok=%s | divisional_status=%s",
        bool(amount_ok),
        bool(date_ok),
        divisional_status,
    )

    DIV_STATUS = {1: "Success", 3: "Cancelled", -1: "In Progress", 0: "Pending"}
    div_label = DIV_STATUS.get(divisional_status, f"Status={divisional_status}")

    # Document Case 1 & 2: pg_payments status=1 but divisional status is -1 or 3
    # → Cannot auto-resolve; requires manual site verification (Hold).
    if pg_has_success_status and divisional_status in (-1, 3):
        trail.append(
            f"Found in {divisional_db_name}.payments "
            f"(matched transaction row: request_date={divisional_payment.get('request_date')}, "
            f"tx_id={divisional_payment.get('transaction_id')!r}) "
            f"but Divisional Status is '{div_label}' — "
            "pg_service shows success but divisional record not finalised"
        )
        return _build_response(
            status="Hold",
            source="divisional_db.payments",
            trail_steps=trail,
            manual_review=True,
        )

    # Full match → Success (amount, date, status, and transaction_id all correct)
    if divisional_status == 1 and amount_ok and date_ok:
        trail.append(
            f"Found in {divisional_db_name}.payments (Amount OK, Date OK, Transaction ID OK, Status: {div_label})"
        )
        return _build_response(
            status="Success", source="divisional_db.payments", trail_steps=trail
        )

    # Mismatch → Hold (document: automated resolution not applicable)
    mismatches = []
    if not amount_ok:
        mismatches.append(
            f"Amount mismatch (pg: {pg_payment.get('amount')}, "
            f"divisional best-match: {divisional_payment.get('amount')})"
        )
    if not date_ok:
        mismatches.append(
            f"Date mismatch (pg: {pg_payment.get('created_at')}, "
            f"divisional best-match: {divisional_payment.get('request_date')})"
        )
    if divisional_status != 1:
        mismatches.append(f"Divisional Status is '{div_label}' (expected Success)")

    trail.append(
        f"Found in {divisional_db_name}.payments (matched transaction row) but verification failed — "
        + ", ".join(mismatches)
    )
    return _build_response(
        status="Hold",
        source="divisional_db.payments",
        trail_steps=trail,
        manual_review=True,
    )


async def _process_full_pipeline(
    recipient_email: str, limit: int
) -> FullPipelineResponse:
    """
    End-to-end pipeline:
    1. Fetch unread emails via IMAP
    2. For each email, extract original complaint table rows
    3. Reconcile every transaction against pg_service + the correct divisional DB
    4. Reply IN THE SAME THREAD using the original column format + Feedback column
    5. Mark email as read
    """
    logger.info(
        "[full-pipeline] Starting | recipient_email=%s | limit=%s",
        recipient_email,
        limit,
    )

    email_service = EmailIngestService()
    sender_service = EmailSendService()
    unread_emails = email_service.fetch_unread_emails(limit=limit)

    processed_emails: List[FullPipelineEmailResponse] = []
    processed_transactions_count = 0
    feedback_emails_sent = 0
    errors: List[str] = []

    for mail in unread_emails:
        msg_id = mail.get("msg_id")
        original_message_id = mail.get(
            "message_id", ""
        )  # RFC-2822 Message-ID for threading
        # Collect CC addresses for Reply All behaviour
        cc_raw = mail.get("cc") or ()
        cc_emails = [
            _extract_email_address(addr)
            for addr in cc_raw
            if _extract_email_address(addr)
        ]
        sender, subject, gateway, transactions, raw_rows = _extract_transaction_items(
            mail
        )

        logger.info(
            "[full-pipeline] Email | msg_id=%s | sender=%s | gateway=%s | transactions=%s",
            msg_id,
            sender,
            gateway,
            len(transactions),
        )

        processed_transaction_items: List[FullPipelineTransactionResponse] = []
        feedbacks: List[str] = []  # "Success" / "Failed" per row
        remarks: List[str] = []  # full reconciliation message per row

        for transaction in transactions:
            tx_id = transaction.transaction_id or ""
            invoice_no = transaction.mutation_invoice_no or ""

            logger.info(
                "[full-pipeline] Reconciling | tx_id=%s | invoice_no=%s",
                tx_id,
                invoice_no,
            )

            try:
                reconciliation = _reconcile_transaction(tx_id, invoice_no)
            except mysql.connector.errors.Error as db_exc:
                # Any mysql.connector error (OperationalError, DatabaseError,
                # InterfaceError, ProgrammingError, etc.) becomes a Hold so
                # the rest of the email can still be processed. Without this
                # wide catch, codes 2003 / 1045 / 1146 (raised as DatabaseError
                # on mysql-connector-python 8.2.0) leak out and 500 the run.
                logger.exception(
                    "[full-pipeline] Reconciliation DB error | tx_id=%s | invoice_no=%s | %s",
                    tx_id, invoice_no, db_exc,
                )
                reconciliation = ReconcileTransactionResponse(
                    transaction_id=tx_id or None,
                    mutation_invoice_no=invoice_no or "",
                    status="Hold",
                    reconciliation_source="db_error",
                    message=(
                        f"DB unreachable during reconciliation ({db_exc}). "
                        "Requires manual review."
                    ),
                )
            except Exception as unexpected_exc:
                # Final safety net: even a non-DB bug (KeyError, TypeError from
                # a new schema, etc.) during reconciliation becomes a Hold
                # rather than crashing the whole 143-row pipeline.
                logger.exception(
                    "[full-pipeline] Unexpected reconciliation error | tx_id=%s | invoice_no=%s | %s",
                    tx_id, invoice_no, unexpected_exc,
                )
                reconciliation = ReconcileTransactionResponse(
                    transaction_id=tx_id or None,
                    mutation_invoice_no=invoice_no or "",
                    status="Hold",
                    reconciliation_source="unexpected_error",
                    message=(
                        f"Unexpected error during reconciliation "
                        f"({type(unexpected_exc).__name__}: {unexpected_exc}). "
                        "Requires manual review."
                    ),
                )
            processed_transactions_count += 1
            # Use exact reconciliation status: Success / Hold / Failed / Duplicate
            feedback_label = reconciliation.status
            feedbacks.append(feedback_label)
            remarks.append(reconciliation.message)

            processed_transaction_items.append(
                FullPipelineTransactionResponse(
                    ticket_id=transaction.ticket_id,
                    transaction_id=transaction.transaction_id,
                    mutation_invoice_no=transaction.mutation_invoice_no,
                    amount=transaction.amount,
                    date=transaction.date,
                    status=reconciliation.status,
                    reconciliation_source=reconciliation.reconciliation_source,
                    message=reconciliation.message,
                    feedback_sent=False,
                )
            )

        # --- Send ONE mirrored reply for all transactions in this email ---
        if raw_rows:
            # Reply subject: prepend "Re: " if not already there
            reply_subject = (
                subject if subject.lower().startswith("re:") else f"Re: {subject}"
            )
            # TODO: Change recipient_email to `sender` to reply to the original
            #       complaint email address once testing is complete.
            # feedback_sent = await sender_service.send_mirrored_reply(
            #     recipient_email=settings.IMAP_EMAIL,  # currently: preyankaranisarkar@gmail.com
            feedback_sent = await sender_service.send_mirrored_reply(
                recipient_email=sender,  # reply to the original complaint sender
                subject=reply_subject,
                raw_rows=raw_rows,
                feedbacks=feedbacks,
                remarks=remarks,
                gateway=gateway,
                in_reply_to=original_message_id,
                references=original_message_id,
                cc_emails=cc_emails,  # Reply All — include original CC recipients
            )

            if feedback_sent:
                feedback_emails_sent += 1
                for item in processed_transaction_items:
                    item.feedback_sent = True
                logger.info(
                    "[full-pipeline] Reply sent | to=%s | rows=%s | msg_id=%s",
                    sender,
                    len(raw_rows),
                    msg_id,
                )
            else:
                errors.append(
                    f"Failed to send reply for subject='{subject}' ({len(raw_rows)} rows)"
                )
                logger.error(
                    "[full-pipeline] Reply FAILED | to=%s | msg_id=%s", sender, msg_id
                )

        # Mark email as read after processing
        if msg_id:
            try:
                email_service.mark_as_read(msg_id)
                logger.info("[full-pipeline] Marked as read | msg_id=%s", msg_id)
            except Exception as exc:
                err_msg = f"Failed to mark email {msg_id} as read: {exc}"
                errors.append(err_msg)
                logger.exception("[full-pipeline] %s", err_msg)

        # Delete temporary attachment files now that processing is complete
        attachment_paths = [
            a.get("path", "") for a in mail.get("attachments", []) if a.get("path")
        ]
        if attachment_paths:
            email_service.delete_attachments(attachment_paths)
            logger.info(
                "[full-pipeline] Deleted %s attachment(s) | msg_id=%s",
                len(attachment_paths),
                msg_id,
            )

        processed_emails.append(
            FullPipelineEmailResponse(
                msg_id=msg_id,
                sender=sender,
                email_subject=subject,
                gateway=gateway,
                transactions=processed_transaction_items,
            )
        )

    response = FullPipelineResponse(
        status="success",
        recipient_email=recipient_email,
        fetched_emails_count=len(unread_emails),
        processed_transactions_count=processed_transactions_count,
        feedback_emails_sent=feedback_emails_sent,
        data=processed_emails,
        errors=errors,
    )
    logger.info(
        "[full-pipeline] Done | emails=%s | txns=%s | replies_sent=%s | errors=%s",
        response.fetched_emails_count,
        response.processed_transactions_count,
        response.feedback_emails_sent,
        len(response.errors),
    )
    return response


@router.get("/email/unread-complaints", response_model=UnreadComplaintFetchResponse)
async def unread_complaints_endpoint(limit: int = Query(20, ge=1, le=100)):
    """
    Fetch unread emails and extract mutation payment complaint rows.

    Supports both Excel attachments and HTML body tables (Excel takes priority).
    This endpoint only reads unread emails and returns parsed complaint info.
    It does not mark emails as read. Temporary attachment files are deleted
    after extraction.
    """
    try:
        email_service = EmailIngestService()
        unread_emails = email_service.fetch_unread_emails(limit=limit)

        matched_items: List[ComplaintEmailResponse] = []
        extracted_total = 0

        for mail in unread_emails:
            subject = mail.get("subject", "") or ""
            body = mail.get("body", "") or ""
            raw_from = mail.get("from", "") or ""
            from_email = _extract_email_address(raw_from)

            keyword_hits = _find_keyword_hits(f"{subject} {body}")

            # Delete any saved attachments before skipping or after processing
            attachment_paths = [
                a.get("path", "") for a in mail.get("attachments", []) if a.get("path")
            ]

            if not keyword_hits:
                if attachment_paths:
                    email_service.delete_attachments(attachment_paths)
                continue

            # _extract_transaction_items handles Excel attachments and HTML fallback;
            # unpack the full tuple (gateway supersedes the one computed above).
            _, _, gateway, tx_rows, _ = _extract_transaction_items(mail)

            # Clean up temp attachment files now that rows have been extracted
            if attachment_paths:
                email_service.delete_attachments(attachment_paths)

            extracted_total += len(tx_rows)
            matched_items.append(
                ComplaintEmailResponse(
                    gateway=gateway,
                    email_subject=subject,
                    sender=from_email,
                    transactions=tx_rows,
                )
            )

        matched_count = len(matched_items)
        return UnreadComplaintFetchResponse(
            status="success",
            message=f"Successfully fetched and parsed {matched_count} unread emails.",
            total_transactions_found=extracted_total,
            data=matched_items,
        )

    except Exception as e:
        logger.error(f"Error extracting unread complaints: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/email/reconcile-transaction",
    response_model=ReconcileTransactionResponse,
)
async def reconcile_transaction_endpoint(request: ReconcileTransactionRequest):
    """
    Reconcile a single transaction using PDF flow:
    1) pg_service.challan
    2) pg_service.pg_payments
    3) divisional_db.payments
    4) pg_payments_history cross-match for failure explanation
    """
    try:
        return _reconcile_transaction(
            request.transaction_id, request.mutation_invoice_no
        )

    except Exception as e:
        logger.exception(
            "[reconcile-transaction] Unhandled error | transaction_id=%s | mutation_invoice_no=%s",
            request.transaction_id,
            request.mutation_invoice_no,
        )
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/email/full-pipeline", response_model=FullPipelineResponse)
async def full_pipeline_endpoint(request: FullPipelineRequest):
    """Run the complete unread-mail -> reconciliation -> feedback pipeline."""

    try:
        return await _process_full_pipeline(
            recipient_email=request.email_address,
            limit=request.limit,
        )
    except Exception as e:
        logger.exception(
            "[full-pipeline] Unhandled error | recipient_email=%s | limit=%s",
            request.email_address,
            request.limit,
        )
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/email/process", response_model=ProcessingResultResponse)
async def process_email_endpoint(request: ProcessEmailRequest):
    """
    Process an email manually

    Args:
        request: Email processing request

    Returns:
        Processing result with decision
    """
    try:
        # Prepare email data
        email_data = {
            "from": request.from_email,
            "to": [],
            "subject": request.subject,
            "body": request.body,
            "attachments": [],
        }

        # Run workflow synchronously
        final_state = run_workflow_sync(email_data)

        # Return result
        return ProcessingResultResponse(
            success=final_state.decision != "FAILED",
            decision=final_state.decision,
            log_id=final_state.log_id,
            feedback_sent=final_state.feedback_sent,
            logs=final_state.logs,
            errors=final_state.errors,
        )

    except Exception as e:
        logger.error(f"Error processing email: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/email/fetch")
async def fetch_emails_endpoint(limit: int = Query(10, ge=1, le=100)):
    """
    Fetch unread emails and queue for processing

    Args:
        limit: Maximum emails to fetch

    Returns:
        Task summary
    """
    try:
        # Queue async task
        task = fetch_and_process_emails_task.delay(limit=limit)

        return {
            "task_id": task.id,
            "status": "processing",
            "message": f"Queued fetch task for up to {limit} emails",
        }

    except Exception as e:
        logger.error(f"Error fetching emails: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/task/{task_id}", response_model=TaskStatusResponse)
async def get_task_status(task_id: str):
    """
    Get status of a processing task

    Args:
        task_id: Celery task ID

    Returns:
        Task status and result
    """
    try:
        task_result = celery_app.AsyncResult(task_id)

        return TaskStatusResponse(
            task_id=task_id,
            status=task_result.state,
            result=task_result.result if task_result.ready() else None,
        )

    except Exception as e:
        logger.error(f"Error getting task status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/logs", response_model=list)
async def get_logs(
    limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)
):
    """
    Get reconciliation logs

    Args:
        limit: Number of logs to return
        offset: Pagination offset

    Returns:
        List of logs
    """
    try:
        logs = ReconciliationQueries.get_logs(limit=limit, offset=offset)
        return logs or []

    except Exception as e:
        logger.error(f"Error fetching logs: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/log/{log_id}", response_model=dict)
async def get_log(log_id: int):
    """
    Get a specific log entry

    Args:
        log_id: Log ID

    Returns:
        Log details
    """
    try:
        log = ReconciliationQueries.get_log(log_id)
        if not log:
            raise HTTPException(status_code=404, detail="Log not found")
        return log

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching log: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/status/{log_id}")
async def get_status(log_id: int):
    """
    Get processing status for a log ID

    Args:
        log_id: Log ID

    Returns:
        Status information
    """
    try:
        log = ReconciliationQueries.get_log(log_id)
        if not log:
            raise HTTPException(status_code=404, detail="Log not found")

        return {
            "log_id": log_id,
            "decision": log.get("decision"),
            "feedback_sent": log.get("feedback_sent"),
            "created_at": log.get("created_at"),
            "updated_at": log.get("updated_at"),
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error getting status: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/stats", response_model=StatisticsResponse)
async def get_statistics():
    """
    Get system statistics

    Returns:
        Statistics summary
    """
    try:
        decision_stats = ReconciliationQueries.get_decision_stats()

        return StatisticsResponse(
            total_processed=sum(decision_stats.values()),
            success_count=decision_stats.get("SUCCESS", 0),
            failed_count=decision_stats.get("FAILED", 0),
            duplicate_count=decision_stats.get("DUPLICATE", 0),
            hold_count=decision_stats.get("HOLD", 0),
            feedback_sent_count=0,  # Can implement if needed
        )

    except Exception as e:
        logger.error(f"Error getting statistics: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/health", response_model=HealthCheckResponse)
async def health_check():
    """
    Health check endpoint

    Returns:
        System health status
    """
    try:
        # Check database
        db_status = "healthy"
        try:
            DatabasePool.initialize()
            from app.db.connection import execute_query

            execute_query("SELECT 1")
        except Exception as e:
            db_status = f"unhealthy: {str(e)}"

        # Check celery
        celery_status = "healthy"
        try:
            from app.services.tasks import health_check_task

            result = health_check_task.apply_async(countdown=0)
            if not result.ready():
                celery_status = "checking"
        except Exception as e:
            celery_status = f"unhealthy: {str(e)}"

        return HealthCheckResponse(
            status=(
                "healthy"
                if db_status == "healthy" and "unhealthy" not in celery_status
                else "degraded"
            ),
            database=db_status,
            celery=celery_status,
            timestamp=datetime.now(),
        )

    except Exception as e:
        logger.error(f"Health check error: {e}")
        return HealthCheckResponse(
            status="unhealthy",
            database="error",
            celery="error",
            timestamp=datetime.now(),
        )
