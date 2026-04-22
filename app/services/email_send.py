"""
SMTP Email sending service for feedback
"""

import aiosmtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import logging
from app.utils.config import get_settings
from typing import Dict, Optional
import asyncio

logger = logging.getLogger(__name__)
settings = get_settings()


class EmailSendService:
    """Service for sending SMTP emails"""

    def __init__(self):
        self.smtp_server = settings.SMTP_SERVER
        self.smtp_port = settings.SMTP_PORT
        self.smtp_email = settings.SMTP_EMAIL
        self.smtp_password = settings.SMTP_PASSWORD
        self.from_name = settings.SMTP_FROM_NAME

    async def send_feedback_email(
        self, recipient_email: str, subject: str, feedback_data: Dict
    ) -> bool:
        """
        Send feedback email to payment sender

        Args:
            recipient_email: Recipient email address
            subject: Email subject
            feedback_data: Dictionary with decision and details

        Returns:
            True if sent successfully
        """
        try:
            # Build email body from template
            email_body = self._build_feedback_body(feedback_data)

            # Create message
            message = MIMEMultipart("alternative")
            message["Subject"] = subject
            message["From"] = f"{self.from_name} <{self.smtp_email}>"
            message["To"] = recipient_email

            # Attach body
            part = MIMEText(email_body, "html")
            message.attach(part)

            # Send via SMTP
            async with aiosmtplib.SMTP(
                hostname=self.smtp_server, port=self.smtp_port
            ) as smtp:
                await smtp.login(self.smtp_email, self.smtp_password)
                await smtp.send_message(message)

            logger.info(f"Feedback email sent to {recipient_email}")
            return True

        except Exception as e:
            logger.error(f"Error sending email: {e}")
            return False

    def _build_feedback_body(self, feedback_data: Dict) -> str:
        """
        Build HTML email body from feedback data

        Supports both:
        1. Single transaction: decision, reason, transaction_id, amount
        2. Multiple transactions: transactions list with feedback status

        Args:
            feedback_data: Decision and details or transactions list

        Returns:
            HTML formatted email body
        """
        # Check if this is a multi-transaction feedback (new format)
        transactions = feedback_data.get("transactions", [])

        if transactions:
            return self._build_transactions_table_email(transactions)

        # Fall back to single transaction format (legacy)
        decision = feedback_data.get("decision", "UNKNOWN")
        reason = feedback_data.get("reason", "No reason provided")
        txn_id = feedback_data.get("transaction_id", "N/A")
        amount = feedback_data.get("amount", "N/A")

        # Color coding for decision
        status_colors = {
            "SUCCESS": "#28a745",
            "FAILED": "#dc3545",
            "DUPLICATE": "#ffc107",
            "HOLD": "#fd7e14",
        }

        status_color = status_colors.get(decision, "#6c757d")

        html_body = f"""
        <html>
        <head>
            <style>
                body {{ font-family: Arial, sans-serif; }}
                .container {{ max-width: 600px; margin: 0 auto; }}
                .header {{ background-color: #f8f9fa; padding: 20px; border-radius: 5px; }}
                .status {{ 
                    display: inline-block; 
                    background-color: {status_color}; 
                    color: white; 
                    padding: 10px 20px; 
                    border-radius: 5px; 
                    font-weight: bold;
                    font-size: 18px;
                }}
                .details {{ margin-top: 20px; }}
                .detail-row {{ margin: 10px 0; }}
                .label {{ font-weight: bold; }}
                .footer {{ margin-top: 30px; color: #666; font-size: 12px; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h2>Payment Verification Result</h2>
                </div>
                
                <div style="margin-top: 20px;">
                    <p>Dear Valued Client,</p>
                    <p>Your payment has been processed and verified. Below are the details:</p>
                    
                    <div style="text-align: center; margin: 30px 0;">
                        <div class="status">{decision}</div>
                    </div>
                    
                    <div class="details">
                        <div class="detail-row">
                            <span class="label">Transaction ID:</span> {txn_id}
                        </div>
                        <div class="detail-row">
                            <span class="label">Amount:</span> {amount}
                        </div>
                        <div class="detail-row">
                            <span class="label">Verification Date:</span> {self._get_current_date()}
                        </div>
                        <div class="detail-row">
                            <span class="label">Reason:</span> {reason}
                        </div>
                    </div>
                    
                    <div style="margin-top: 30px; background-color: #f8f9fa; padding: 15px; border-radius: 5px;">
                        <p><strong>Decision Status Explanation:</strong></p>
                        <ul>
                            <li><strong>SUCCESS:</strong> Payment has been successfully reconciled with our records.</li>
                            <li><strong>FAILED:</strong> No matching record found in our system.</li>
                            <li><strong>DUPLICATE:</strong> Payment appears to be a duplicate of an existing transaction.</li>
                            <li><strong>HOLD:</strong> Payment requires manual review due to discrepancies.</li>
                        </ul>
                    </div>
                    
                    <p style="margin-top: 20px;">
                        If you have any questions, please contact our support team.
                    </p>
                </div>
                
                <div class="footer">
                    <p>This is an automated email. Please do not reply to this address.</p>
                    <p>© 2024 Payment Reconciliation System. All rights reserved.</p>
                </div>
            </div>
        </body>
        </html>
        """

        return html_body

    def _build_transactions_table_email(self, transactions: list) -> str:
        """
        Build HTML email body with transaction table and feedback column

        Args:
            transactions: List of transaction dicts with transaction_id, amount, date, status, message

        Returns:
            HTML formatted email with transaction table
        """
        # Build table rows
        table_rows = ""
        success_count = 0
        failed_count = 0

        for txn in transactions:
            status = txn.get("status", "Unknown").upper()
            feedback = "Success" if status == "SUCCESS" else "Failed"

            if status == "SUCCESS":
                success_count += 1
                feedback_color = "#28a745"  # Green
            else:
                failed_count += 1
                feedback_color = "#dc3545"  # Red

            table_rows += f"""
            <tr>
                <td style="border: 1px solid #ddd; padding: 10px;">{txn.get('transaction_id', 'N/A')}</td>
                <td style="border: 1px solid #ddd; padding: 10px;">{txn.get('amount', 'N/A')}</td>
                <td style="border: 1px solid #ddd; padding: 10px;">{txn.get('date', 'N/A')}</td>
                <td style="border: 1px solid #ddd; padding: 10px;">{txn.get('message', '')}</td>
                <td style="border: 1px solid #ddd; padding: 10px; font-weight: bold; color: white; background-color: {feedback_color};">
                    {feedback}
                </td>
            </tr>
            """

        html_body = f"""
        <html>
        <head>
            <style>
                body {{ font-family: Arial, sans-serif; line-height: 1.6; }}
                .container {{ max-width: 900px; margin: 0 auto; padding: 20px; }}
                .header {{ background-color: #f8f9fa; padding: 20px; border-radius: 5px; margin-bottom: 20px; }}
                .summary {{ background-color: #e7f3ff; padding: 15px; border-radius: 5px; margin: 20px 0; border-left: 4px solid #2196F3; }}
                .summary-item {{ display: inline-block; margin-right: 30px; }}
                .summary-item .label {{ font-weight: bold; color: #333; }}
                .summary-item .value {{ font-size: 18px; font-weight: bold; margin-top: 5px; }}
                .success {{ color: #28a745; }}
                .failed {{ color: #dc3545; }}
                table {{ width: 100%; border-collapse: collapse; margin: 20px 0; }}
                th {{ background-color: #f8f9fa; padding: 12px; text-align: left; font-weight: bold; border-bottom: 2px solid #ddd; }}
                td {{ border: 1px solid #ddd; padding: 10px; }}
                tr:nth-child(even) {{ background-color: #f9f9f9; }}
                .footer {{ margin-top: 30px; color: #666; font-size: 12px; border-top: 1px solid #ddd; padding-top: 15px; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h2>Payment Verification Report</h2>
                    <p>Verification Date: {self._get_current_date()}</p>
                </div>
                
                <p>Dear Valued Client,</p>
                <p>Your payment complaint has been processed and verified. Below is the detailed report for all transactions:</p>
                
                <div class="summary">
                    <div class="summary-item">
                        <div class="label">Total Transactions:</div>
                        <div class="value">{len(transactions)}</div>
                    </div>
                    <div class="summary-item">
                        <div class="label">Successful:</div>
                        <div class="value success">{success_count}</div>
                    </div>
                    <div class="summary-item">
                        <div class="label">Failed:</div>
                        <div class="value failed">{failed_count}</div>
                    </div>
                </div>
                
                <table>
                    <thead>
                        <tr>
                            <th>Transaction ID</th>
                            <th>Amount</th>
                            <th>Date</th>
                            <th>Reason</th>
                            <th>Feedback</th>
                        </tr>
                    </thead>
                    <tbody>
                        {table_rows}
                    </tbody>
                </table>
                
                <div style="background-color: #f8f9fa; padding: 15px; border-radius: 5px; margin: 20px 0;">
                    <p><strong>Status Explanation:</strong></p>
                    <ul>
                        <li><strong>Success:</strong> Transaction has been successfully reconciled with our records.</li>
                        <li><strong>Failed:</strong> No matching record found in our system or amount mismatch detected.</li>
                    </ul>
                </div>
                
                <p>If you have any questions or discrepancies, please contact our support team immediately.</p>
                
                <div class="footer">
                    <p>This is an automated email. Please do not reply to this address.</p>
                    <p>© 2024 Payment Reconciliation System. All rights reserved.</p>
                </div>
            </div>
        </body>
        </html>
        """

        return html_body

    @staticmethod
    def _get_current_date() -> str:
        """Get current date in readable format"""
        from datetime import datetime

        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def send_sync(
        self, recipient_email: str, subject: str, feedback_data: Dict
    ) -> bool:
        """
        Synchronous wrapper for async send

        Args:
            recipient_email: Recipient email
            subject: Email subject
            feedback_data: Feedback data

        Returns:
            Success status
        """
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

        return loop.run_until_complete(
            self.send_feedback_email(recipient_email, subject, feedback_data)
        )
