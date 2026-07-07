"""HTML/Excel extraction helpers for payment complaint emails."""

import re
import html
import logging
from typing import Dict, List, Tuple

from app.utils.excel_parser import extract_rows_from_excel, is_excel_attachment
from app.api.schemas import ComplaintTransactionResponse

logger = logging.getLogger(__name__)

HEADER_KEYWORDS = (
    "txn", "transaction", "trx", "wallet", "merchant", "ticket", "amount",
)


def extract_email_address(raw_sender: str) -> str:
    match = re.search(
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", raw_sender or ""
    )
    return match.group(0).lower() if match else (raw_sender or "").strip().lower()


def detect_gateway(sender: str, subject: str, body: str) -> str:
    probe = f"{sender} {subject} {body}".lower()
    if "@nagad" in probe or "nagad" in probe:
        return "Nagad"
    if "@upay" in probe or "upay" in probe:
        return "Upay"
    if "@bkash" in probe or "bkash" in probe:
        return "bKash"
    return "Unknown"


def find_keyword_hits(text: str, keywords: List[str]) -> List[str]:
    text_norm = text.lower()
    return [kw for kw in keywords if kw in text_norm]


def _clean_html_cell(raw: str) -> str:
    no_tags = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(no_tags)).strip()


def _normalize_header(header: str) -> str:
    return re.sub(r"\s+", " ", header.strip().lower())


def _canonical_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def _is_payment_header(cells: List[str]) -> bool:
    joined = " ".join(_normalize_header(c) for c in cells)
    return any(kw in joined for kw in HEADER_KEYWORDS)


def extract_rows_from_html_table(body: str) -> List[Dict[str, str]]:
    table_blocks = re.findall(
        r"<table[^>]*>.*?</table>", body, flags=re.IGNORECASE | re.DOTALL
    )
    if not table_blocks:
        table_blocks = [body]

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
        header_idx = None
        for idx, candidate in enumerate(table_rows):
            if _is_payment_header(candidate):
                header_idx = idx
                break
        if header_idx is None:
            continue
        headers = table_rows[header_idx]
        data_rows = table_rows[header_idx + 1:]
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
    alias_keys = [_canonical_key(a) for a in aliases]
    for key, value in source_fields.items():
        key_norm = _canonical_key(key)
        if any(alias and alias in key_norm for alias in alias_keys):
            return value
    return ""


def _to_complaint_transaction(
    source_fields: Dict[str, str], gateway: str
) -> ComplaintTransactionResponse:
    common_ticket_aliases = ["ticket id", "ticketid", "ticket"]

    field_map = {
        "bkash": {
            "transaction_id": ["transactionid", "transaction id", "txn id", "trx id"],
            "invoice": ["merchant invoice number", "merchant invoice", "invoice no", "invoice"],
            "date": ["transaction date and time", "transaction date & time", "transaction date", "date"],
            "amount": ["transaction amount", "amount", "txn amount"],
        },
        "nagad": {
            "transaction_id": ["txn_id", "txn id", "transactionid", "transaction id", "trx id"],
            "invoice": ["ref_1", "ref 1", "merchant invoice number", "merchant invoice", "invoice"],
            "date": ["transaction_date & time", "transaction date & time", "transaction date and time", "date"],
            "amount": ["txn_amount", "txn amount", "transaction amount", "amount"],
        },
        "upay": {
            "transaction_id": ["trx id", "txn id", "transaction id"],
            "invoice": ["merchant trx id", "merchant trxid", "merchant transaction id", "merchant invoice number"],
            "date": ["completed at", "date", "transaction date", "transaction date and time"],
            "amount": ["amount", "txn amount", "transaction amount"],
        },
        "ekpay": {
            "transaction_id": ["transaction id", "txn id", "trx id", "merchant trx id"],
            "invoice": ["invoice", "invoice no", "merchant invoice", "merchant invoice number", "ref_1"],
            "date": ["date", "transaction date", "transaction date and time"],
            "amount": ["amount", "txn amount", "transaction amount"],
        },
        "unknown": {
            "transaction_id": ["txn id", "txn_id", "transaction id", "transactionid", "trx id"],
            "invoice": ["merchant invoice number", "merchant invoice", "merchant trx id", "ref_1", "invoice no"],
            "date": ["transaction date and time", "transaction date & time", "transaction_date & time", "date"],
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
        ["payee mobile_no", "payee mobile no", "payee mobile", "mobile_no", "mobile no", "account_no", "account no", "from"],
    )
    merchant_name = _pick_value(source_fields, ["merchant name", "merchant_name", "biller name", "biller_name"])
    merchant_no = _pick_value(source_fields, ["merchant no", "merchant_no", "merchant number", "merchant no."])
    reconciled_status = _pick_value(source_fields, ["reconciled status", "reconciled_status", "status"])
    claim_type = _pick_value(source_fields, ["claim type", "claim_type", "sub category", "sub_category", "remarks"])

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


def extract_transaction_items(
    email_data: Dict,
) -> Tuple[str, str, str, List[ComplaintTransactionResponse], List[Dict[str, str]]]:
    subject = email_data.get("subject", "") or ""
    body = email_data.get("body", "") or ""
    raw_from = email_data.get("from", "") or ""
    sender = extract_email_address(raw_from)
    gateway = detect_gateway(sender, subject, body)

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
                filename, len(excel_rows),
            )
            all_raw_rows.extend(excel_rows)

    if not all_raw_rows:
        all_raw_rows = extract_rows_from_html_table(body)

    pairs = [(row, _to_complaint_transaction(row, gateway)) for row in all_raw_rows]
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
