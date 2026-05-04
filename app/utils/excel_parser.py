"""Utility for extracting transaction rows from Excel attachments."""

import logging
from typing import Dict, List

import pandas as pd

logger = logging.getLogger(__name__)

# Supported Excel MIME types / extensions
EXCEL_EXTENSIONS = {".xlsx", ".xls", ".xlsm", ".xlsb"}
EXCEL_MIME_TYPES = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "application/vnd.ms-excel.sheet.macroEnabled.12",
}


def is_excel_attachment(filename: str) -> bool:
    """Return True if the filename has a recognised Excel extension."""
    if not filename:
        return False
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return ext in EXCEL_EXTENSIONS


def extract_rows_from_excel(filepath: str) -> List[Dict[str, str]]:
    """
    Read an Excel file and return all non-empty rows as a list of string dicts.

    Column headers are preserved exactly as they appear in the sheet so that the
    existing ``_to_complaint_transaction()`` gateway mapping in routes.py can
    resolve them using the same alias lists.

    Bkash sheet columns (from the Process PDF):
        TransactionID, Merchant Invoice Number, Transaction Date and Time,
        Transaction Amount, …

    Nagad sheet columns:
        TXN_ID, REF_1, Transaction_Date & Time, TXN_Amount, …

    Upay sheet columns:
        Merchant Trx ID (used as both tx_id and invoice), Date, Amount, …

    Args:
        filepath: Absolute or relative path to the ``.xlsx`` / ``.xls`` file.

    Returns:
        List of row dicts, e.g.
        [{"TransactionID": "DD22PUI4J6", "Transaction Amount": "500", ...}, ...]
        Returns an empty list on any read/parse error.
    """
    try:
        # engine=None lets pandas auto-detect .xlsx vs .xls
        df = pd.read_excel(filepath, dtype=str, engine=None)

        # Drop rows and columns that are entirely NaN/empty
        df = df.dropna(how="all", axis=0)
        df = df.dropna(how="all", axis=1)
        df = df.fillna("")

        # Strip whitespace from header names
        df.columns = [str(col).strip() for col in df.columns]

        # Convert to list of dicts; all values are already str (dtype=str)
        rows: List[Dict[str, str]] = []
        for record in df.to_dict(orient="records"):
            cleaned = {str(k): str(v).strip() for k, v in record.items()}
            # Skip rows where every value is blank
            if any(v for v in cleaned.values()):
                rows.append(cleaned)

        logger.info(
            "Excel parsed | file=%s | rows=%s | columns=%s",
            filepath,
            len(rows),
            list(df.columns),
        )
        return rows

    except Exception as exc:
        logger.error(
            "Failed to parse Excel attachment | file=%s | error=%s", filepath, exc
        )
        return []
