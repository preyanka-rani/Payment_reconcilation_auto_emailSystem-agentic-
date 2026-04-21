"""
Database query operations for reconciliation system
"""

from app.db.connection import execute_query, get_db_connection
from typing import Dict, Optional, List
import logging

logger = logging.getLogger(__name__)


class PaymentQueries:
    """All payment-related database queries"""

    @staticmethod
    def check_challan(transaction_id: str) -> Optional[Dict]:
        """
        Check if challan exists for given transaction ID

        Args:
            transaction_id: Unique transaction identifier

        Returns:
            Challan record or None
        """
        query = """
            SELECT id, challan_number, amount, transaction_id, status
            FROM challans
            WHERE transaction_id = %s
            LIMIT 1
        """
        return execute_query(query, (transaction_id,))

    @staticmethod
    def check_pg_payment(pay_unique_id: str) -> Optional[Dict]:
        """
        Check if payment gateway payment exists

        Args:
            pay_unique_id: Unique payment ID from gateway

        Returns:
            Payment record or None
        """
        query = """
            SELECT id, pay_unique_id, transaction_id, amount, status, payment_date
            FROM payments
            WHERE pay_unique_id = %s
            LIMIT 1
        """
        return execute_query(query, (pay_unique_id,))

    @staticmethod
    def check_payment_history(pay_unique_id: str) -> List[Dict]:
        """
        Get payment history for a payment ID (check for duplicates)

        Args:
            pay_unique_id: Unique payment ID

        Returns:
            List of payment records
        """
        query = """
            SELECT id, transaction_id, amount, status, payment_date, created_at
            FROM payments
            WHERE pay_unique_id = %s
            ORDER BY created_at DESC
        """
        return execute_query(query, (pay_unique_id,), fetch_all=True) or []

    @staticmethod
    def check_client_history(client_id: int, transaction_id: str) -> List[Dict]:
        """
        Check client's transaction history

        Args:
            client_id: Client identifier
            transaction_id: Transaction to check

        Returns:
            List of client history records
        """
        query = """
            SELECT id, transaction_id, pay_unique_id, action, amount, notes, created_at
            FROM client_history
            WHERE client_id = %s AND transaction_id = %s
            ORDER BY created_at DESC
            LIMIT 10
        """
        return execute_query(query, (client_id, transaction_id), fetch_all=True) or []

    @staticmethod
    def check_division_status(division_id: int) -> Optional[Dict]:
        """
        Check division status (active/inactive)

        Args:
            division_id: Division identifier

        Returns:
            Division status record or None
        """
        query = """
            SELECT id, division_id, division_name, status
            FROM division_status
            WHERE division_id = %s
            LIMIT 1
        """
        return execute_query(query, (division_id,))

    @staticmethod
    def get_client_by_id(client_id: int) -> Optional[Dict]:
        """
        Get client information

        Args:
            client_id: Client identifier

        Returns:
            Client record or None
        """
        query = """
            SELECT id, challan_number, amount, client_id, status
            FROM challans
            WHERE client_id = %s
            LIMIT 1
        """
        return execute_query(query, (client_id,))

    @staticmethod
    def create_payment_record(
        pay_unique_id: str, transaction_id: str, amount: float, client_id: int
    ) -> int:
        """
        Create a new payment record

        Returns:
            Affected rows count
        """
        query = """
            INSERT INTO payments (pay_unique_id, transaction_id, amount, client_id, payment_date, status)
            VALUES (%s, %s, %s, %s, NOW(), 'PENDING')
        """
        return execute_query(query, (pay_unique_id, transaction_id, amount, client_id))

    @staticmethod
    def update_payment_status(pay_unique_id: str, status: str) -> int:
        """
        Update payment status

        Returns:
            Affected rows count
        """
        query = """
            UPDATE payments
            SET status = %s, updated_at = NOW()
            WHERE pay_unique_id = %s
        """
        return execute_query(query, (status, pay_unique_id))

    @staticmethod
    def update_challan_status(transaction_id: str, status: str) -> int:
        """
        Update challan status

        Returns:
            Affected rows count
        """
        query = """
            UPDATE challans
            SET status = %s, updated_at = NOW()
            WHERE transaction_id = %s
        """
        return execute_query(query, (status, transaction_id))


class ReconciliationQueries:
    """Reconciliation log queries"""

    @staticmethod
    def create_log(
        email_from: str, email_subject: str, parsed_data: dict, validation_status: str
    ) -> int:
        """
        Create a new reconciliation log entry

        Returns:
            Last inserted ID
        """
        import json

        query = """
            INSERT INTO reconciliation_logs 
            (email_from, email_subject, parsed_data, validation_status, created_at)
            VALUES (%s, %s, %s, %s, NOW())
        """
        with get_db_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                query,
                (email_from, email_subject, json.dumps(parsed_data), validation_status),
            )
            return cursor.lastrowid

    @staticmethod
    def update_log_reconciliation(
        log_id: int, reconciliation_result: dict, decision: str, decision_reason: str
    ) -> int:
        """
        Update log with reconciliation results

        Returns:
            Affected rows count
        """
        import json

        query = """
            UPDATE reconciliation_logs
            SET reconciliation_result = %s, decision = %s, decision_reason = %s, updated_at = NOW()
            WHERE id = %s
        """
        return execute_query(
            query,
            (json.dumps(reconciliation_result), decision, decision_reason, log_id),
        )

    @staticmethod
    def mark_feedback_sent(log_id: int) -> int:
        """
        Mark that feedback email was sent

        Returns:
            Affected rows count
        """
        query = """
            UPDATE reconciliation_logs
            SET feedback_sent = TRUE, feedback_sent_at = NOW(), updated_at = NOW()
            WHERE id = %s
        """
        return execute_query(query, (log_id,))

    @staticmethod
    def get_log(log_id: int) -> Optional[Dict]:
        """Get a specific reconciliation log"""
        query = """
            SELECT * FROM reconciliation_logs WHERE id = %s
        """
        return execute_query(query, (log_id,))

    @staticmethod
    def get_logs(limit: int = 100, offset: int = 0) -> List[Dict]:
        """Get recent logs"""
        query = """
            SELECT * FROM reconciliation_logs
            ORDER BY created_at DESC
            LIMIT %s OFFSET %s
        """
        return execute_query(query, (limit, offset), fetch_all=True) or []

    @staticmethod
    def get_decision_stats() -> Dict:
        """Get statistics on decisions"""
        query = """
            SELECT decision, COUNT(*) as count
            FROM reconciliation_logs
            WHERE decision IS NOT NULL
            GROUP BY decision
        """
        results = execute_query(query, fetch_all=True) or []
        return {r["decision"]: r["count"] for r in results}
