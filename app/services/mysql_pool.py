"""MySQL connection pool with retry/backoff for 3 database clusters."""

import re
import time
import threading
import logging
from datetime import datetime
from typing import Dict, Optional, List

import mysql.connector
from mysql.connector import pooling
from mysql.connector.errors import InterfaceError, OperationalError

from app.utils.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

MUTATION_KEYWORDS = [
    "mutation", "e-mutation", "e namjari", "e-namjari",
    "ministry of land", "merchant payment", "dispute", "complaint",
    "bill information not updated",
]

DIVISION_DB_MAP: dict[str, str] = {
    "1": "mutation_barisal",
    "2": "mutation_chottogram",
    "3": "mutation_dhaka",
    "4": "mutation_khulna",
    "5": "mutation_rajshahi",
    "6": "mutation_rangpur",
    "7": "mutation_sylhet",
    "8": "mutation_mymensingh",
}

CLUSTER2_DIVISIONAL_DBS: set[str] = {
    "mutation_barisal", "mutation_chottogram",
    "mutation_khulna", "mutation_mymensingh",
}

COURT_FEE_AMOUNT = 20.0

_POOL_REGISTRY: Dict[str, pooling.MySQLConnectionPool] = {}
_POOL_LOCK = threading.Lock()
_POOL_SIZE = 8
_RETRYABLE_ERRNOS = {2013, 2003, 1040}
_RETRY_BACKOFF_SECS = (0.5, 1.0, 2.0)


def _get_divisional_db_name(division_id: str | None) -> str:
    if division_id and division_id in DIVISION_DB_MAP:
        return DIVISION_DB_MAP[division_id]
    return settings.DIVISIONAL_DB_NAME


def _get_divisional_cluster_params(db_name: str) -> tuple:
    if db_name in CLUSTER2_DIVISIONAL_DBS:
        return (
            settings.CLUSTER2_DB_HOST,
            int(settings.CLUSTER2_DB_PORT or 3306),
            settings.CLUSTER2_DB_USER,
            settings.CLUSTER2_DB_PASSWORD,
        )
    return (
        settings.DIVISIONAL_DB_HOST,
        int(settings.DIVISIONAL_DB_PORT or 3306),
        settings.DIVISIONAL_DB_USER,
        settings.DIVISIONAL_DB_PASSWORD,
    )


def _resolve_mysql_target(database: str) -> tuple:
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
    safe_user = re.sub(r"[^A-Za-z0-9_.]", "_", user or "user")
    safe_db = re.sub(r"[^A-Za-z0-9_.]", "_", database or "db")
    return f"pool_{host}_{port}_{safe_user}_{safe_db}"


def _get_pool(host: str, port: int, user: str, password: str, database: str):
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
    delays = (0.0,) + _RETRY_BACKOFF_SECS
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
    assert last_exc is not None
    raise last_exc


def query_mysql_one(
    query: str, params: tuple = (), database: str | None = None
) -> Dict | None:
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
                conn.close()
            except Exception:
                pass

    return _execute_with_retry(_run, label=f"one|{database}")


def query_mysql_many(
    query: str, params: tuple = (), database: str | None = None
) -> List[Dict]:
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
                conn.close()
            except Exception:
                pass

    return _execute_with_retry(_run, label=f"many|{database}")


def parse_client_unique_id(client_unique_id: str) -> tuple:
    if not client_unique_id:
        return None, None, settings.DIVISIONAL_DB_NAME
    parts = client_unique_id.split("#")
    if len(parts) < 3:
        return None, None, settings.DIVISIONAL_DB_NAME
    division_id = parts[1]
    application_id = parts[2]
    db_name = _get_divisional_db_name(division_id)
    return division_id, application_id, db_name


def to_float(value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def amount_matches(input_amount: float | None, db_amount) -> bool:
    if input_amount is None:
        return False
    db_val = to_float(db_amount)
    if db_val is None:
        return False
    return abs(float(input_amount) - db_val) < 0.01


def date_matches(pg_created_at, divisional_request_date) -> bool:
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


def find_best_divisional_match(rows: List[Dict], pg_created_at) -> Dict | None:
    if not rows:
        return None
    if not pg_created_at:
        return rows[0]
    if isinstance(pg_created_at, datetime):
        pg_dt = pg_created_at
    else:
        try:
            pg_dt = datetime.fromisoformat(str(pg_created_at))
        except ValueError:
            return rows[0]
    best_row = None
    best_delta = None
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


def find_in_history(invoice_no: str) -> bool:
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
                row = query_mysql_one(query, params, database=settings.PG_SERVICE_DB_NAME)
                if row:
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return False
