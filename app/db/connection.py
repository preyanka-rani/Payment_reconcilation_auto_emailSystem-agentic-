"""Database connection and configuration."""

import logging
import sqlite3
from contextlib import contextmanager
from typing import Generator

import mysql.connector
from mysql.connector import pooling

from app.utils.config import get_settings

logger = logging.getLogger(__name__)

settings = get_settings()


def _is_sqlite() -> bool:
    return settings.DB_ENGINE.lower() == "sqlite"


def _adapt_query_for_sqlite(query: str) -> str:
    """Convert MySQL-style placeholders and functions for SQLite."""
    converted = query.replace("%s", "?")
    converted = converted.replace("NOW()", "CURRENT_TIMESTAMP")
    converted = converted.replace("TRUE", "1")
    converted = converted.replace("FALSE", "0")
    return converted


class DatabasePool:
    """MySQL connection pool"""

    _pool = None

    @classmethod
    def initialize(cls):
        """Initialize connection pool"""
        if cls._pool is None:
            try:
                if _is_sqlite():
                    # SQLite does not need a connection pool.
                    cls._pool = "sqlite"
                    logger.info(
                        "SQLite mode enabled (db file: %s)",
                        settings.DB_SQLITE_PATH,
                    )
                else:
                    cls._pool = pooling.MySQLConnectionPool(
                        pool_name="payment_pool",
                        pool_size=5,
                        pool_reset_session=True,
                        host=settings.DB_HOST,
                        port=settings.DB_PORT,
                        user=settings.DB_USER,
                        password=settings.DB_PASSWORD,
                        database=settings.DB_NAME,
                        autocommit=False,
                    )
                    logger.info("MySQL pool initialized successfully")
            except mysql.connector.Error as e:
                logger.error(f"Error initializing database pool: {e}")
                raise

    @classmethod
    def get_connection(cls):
        """Get connection from pool"""
        if cls._pool is None:
            cls.initialize()
        if _is_sqlite():
            conn = sqlite3.connect(settings.DB_SQLITE_PATH)
            conn.row_factory = sqlite3.Row
            return conn
        return cls._pool.get_connection()


@contextmanager
def get_db_connection() -> Generator:
    """
    Context manager for database connections
    Usage:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM payments")
    """
    conn = DatabasePool.get_connection()
    try:
        yield conn
        conn.commit()
    except Exception as e:
        conn.rollback()
        logger.error(f"Database error: {e}")
        raise
    finally:
        conn.close()


def execute_query(query: str, params: tuple = None, fetch_all: bool = False):
    """
    Execute a query and return results

    Args:
        query: SQL query string
        params: Query parameters
        fetch_all: If True, fetch all results, else fetch one

    Returns:
        Query results or count of affected rows
    """
    with get_db_connection() as conn:
        if _is_sqlite():
            cursor = conn.cursor()
            query = _adapt_query_for_sqlite(query)
        else:
            cursor = conn.cursor(dictionary=True)
        try:
            if params:
                cursor.execute(query, params)
            else:
                cursor.execute(query)

            if query.strip().upper().startswith("SELECT"):
                if _is_sqlite():
                    rows = cursor.fetchall() if fetch_all else cursor.fetchone()
                    if rows is None:
                        return None
                    if fetch_all:
                        return [dict(r) for r in rows]
                    return dict(rows)
                return cursor.fetchall() if fetch_all else cursor.fetchone()
            else:
                return cursor.rowcount
        finally:
            cursor.close()


def execute_many(query: str, data: list):
    """
    Execute multiple queries with different parameters

    Args:
        query: SQL query string with placeholders
        data: List of parameter tuples

    Returns:
        Affected rows count
    """
    with get_db_connection() as conn:
        if _is_sqlite():
            query = _adapt_query_for_sqlite(query)
        cursor = conn.cursor()
        try:
            cursor.executemany(query, data)
            return cursor.rowcount
        finally:
            cursor.close()
