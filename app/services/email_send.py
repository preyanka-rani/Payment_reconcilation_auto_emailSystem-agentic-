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

        Args:
            feedback_data: Decision and details

        Returns:
            HTML formatted email body
        """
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
