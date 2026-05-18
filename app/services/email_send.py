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
import html
import imaplib
import time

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
            # Port 465 = implicit SSL/TLS; port 587 = STARTTLS
            _use_tls = self.smtp_port == 465
            async with aiosmtplib.SMTP(
                hostname=self.smtp_server,
                port=self.smtp_port,
                use_tls=_use_tls,
            ) as smtp:
                if self.smtp_port == 587:
                    await smtp.starttls()
                await smtp.login(self.smtp_email, self.smtp_password)
                await smtp.send_message(message)

            # Save a copy to the Sent folder so the mailbox shows a record
            await asyncio.get_event_loop().run_in_executor(
                None, self._save_to_sent_folder, message
            )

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
        gateway = feedback_data.get("gateway", "")

        if transactions:
            return self._build_transactions_table_email(transactions, gateway)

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

    def _build_transactions_table_email(
        self, transactions: list, gateway: str = ""
    ) -> str:
        """
        Build complaint-style HTML email with transaction table and feedback column.

        Args:
            transactions: List of transaction dicts
            gateway: Payment gateway label for fallback claim text

        Returns:
            HTML formatted email with transaction table
        """
        gateway_name = gateway or "payment gateway"
        fallback_claim_type = (
            f"Amount deducted from {gateway_name} but payment was not successful"
        )

        def _safe(value) -> str:
            if value is None:
                return ""
            return html.escape(str(value))

        table_rows = ""
        success_count = 0
        failed_count = 0

        for txn in transactions:
            status = txn.get("status", "Unknown").upper()
            feedback = "Success" if status == "SUCCESS" else "Failed"
            if status == "SUCCESS":
                success_count += 1
                feedback_color = "#008a2e"
            else:
                failed_count += 1
                feedback_color = "#c62828"

            claim_type = txn.get("claim_type") or fallback_claim_type
            ref_1 = txn.get("ref_1") or txn.get("transaction_id") or ""
            reconciled_status = txn.get("reconciled_status") or "SUCCESSFUL"

            table_rows += f"""
            <tr>
                <td>{_safe(txn.get('transaction_id') or 'N/A')}</td>
                <td>{_safe(txn.get('amount') if txn.get('amount') is not None else 'N/A')}</td>
                <td>{_safe(txn.get('date') or 'N/A')}</td>
                <td>{_safe(txn.get('payee_mobile_no') or 'N/A')}</td>
                <td>{_safe(txn.get('merchant_name') or 'E-Namjari')}</td>
                <td>{_safe(txn.get('merchant_no') or '1704161254')}</td>
                <td>{_safe(ref_1)}</td>
                <td>{_safe(reconciled_status)}</td>
                <td>{_safe(claim_type)}</td>
                <td style="color: {feedback_color}; font-weight: 700;">{feedback}
                </td>
            </tr>
            """

        html_body = f"""
        <html>
        <head>
            <style>
                body {{ font-family: Arial, sans-serif; line-height: 1.55; color: #222; }}
                .container {{ max-width: 1240px; margin: 0 auto; padding: 12px; }}
                p {{ margin: 8px 0; }}
                table {{ width: 100%; border-collapse: collapse; margin: 14px 0; }}
                th {{
                    background-color: #466f1d;
                    color: #fff;
                    border: 1px solid #2f4f14;
                    padding: 8px;
                    text-align: center;
                    font-weight: 700;
                }}
                td {{
                    border: 1px solid #6f6f6f;
                    padding: 8px;
                    vertical-align: top;
                }}
                .note {{ margin-top: 14px; font-weight: 700; }}
                .signature {{ margin-top: 20px; }}
                .signature p {{ margin: 2px 0; }}
            </style>
        </head>
        <body>
            <div class="container">
                <p>Dear Concern,</p>
                <p>
                    <strong>For the successful transaction:</strong>
                    This transaction is successful and applicants are receiving the next service.
                </p>
                <p>
                    <strong>For the failed transaction:</strong>
                    The applicant also re-paid for this payment with another transaction and generated challan accordingly.
                    That's why requesting to cancel and refund the transaction amount based on your policy.
                </p>
                <p class="note">Please take a look at the data below to identify the successes and failures.</p>

                <table>
                    <thead>
                        <tr>
                            <th>TXN_ID</th>
                            <th>TXN Amount</th>
                            <th>Transaction_Date &amp; Time</th>
                            <th>Payee Mobile_No</th>
                            <th>Merchant Name</th>
                            <th>MERCHANT NO</th>
                            <th>REF_1</th>
                            <th>Reconciled Status</th>
                            <th>Claim Type</th>
                            <th>Feedback</th>
                        </tr>
                    </thead>
                    <tbody>
                        {table_rows}
                    </tbody>
                </table>

                <div class="signature">
                    <p><strong>Thanks &amp; Regards:</strong></p>
                    <p>-------------------------------</p>
                    <p>Preyanka Rani</p>
                    <p>Machine Learning Engineer</p>
                    <p>Business Automation Ltd (Pallabi Office)</p>
                    <p>4-Sujat Nagar, Sujat Mansion, Level 6,</p>
                    <p>Pallabi, Mirpur 12, Dhaka - 1216.</p>
                    <p>Mobile: +88 01755396905</p>
                    <p style="margin-top: 12px; color: #666; font-size: 12px;">
                        This is an automated email generated on {self._get_current_date()}.
                    </p>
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

    # ------------------------------------------------------------------
    # Mirrored-reply: preserves original email columns, adds Feedback
    # ------------------------------------------------------------------

    async def send_mirrored_reply(
        self,
        recipient_email: str,
        subject: str,
        raw_rows: list,
        feedbacks: list,
        remarks: list = None,
        gateway: str = "",
        in_reply_to: str = "",
        references: str = "",
        cc_emails: list = None,
    ) -> bool:
        """
        Send a feedback email that mirrors the original complaint table exactly,
        adding a 'Feedback' column and a 'System Remarks' column with the full
        reconciliation explanation.

        Sets In-Reply-To and References so the reply appears in the same thread.
        Sends CC to all original CC recipients (Reply All behaviour).
        """
        try:
            body_html = self._build_mirrored_body(raw_rows, feedbacks, remarks or [], gateway)

            message = MIMEMultipart("alternative")
            message["Subject"] = subject
            message["From"] = f"{self.from_name} <{self.smtp_email}>"
            message["To"] = recipient_email
            if cc_emails:
                message["Cc"] = ", ".join(cc_emails)
            if in_reply_to:
                message["In-Reply-To"] = in_reply_to
                message["References"] = references or in_reply_to

            message.attach(MIMEText(body_html, "html"))

            # All recipients for SMTP RCPT TO (To + CC)
            all_recipients = [recipient_email] + (cc_emails or [])

            # Port 465 = implicit SSL/TLS; port 587 = STARTTLS
            _use_tls = self.smtp_port == 465
            async with aiosmtplib.SMTP(
                hostname=self.smtp_server,
                port=self.smtp_port,
                use_tls=_use_tls,
            ) as smtp:
                if self.smtp_port == 587:
                    await smtp.starttls()
                await smtp.login(self.smtp_email, self.smtp_password)
                await smtp.send_message(message, recipients=all_recipients)

            # Save a copy to the Sent folder so the mailbox shows a record
            await asyncio.get_event_loop().run_in_executor(
                None, self._save_to_sent_folder, message
            )

            logger.info(
                "Mirrored reply sent | to=%s | rows=%s | in_reply_to=%s",
                recipient_email,
                len(raw_rows),
                in_reply_to,
            )
            return True

        except Exception as e:
            logger.error("Error sending mirrored reply: %s", e)
            return False

    def send_mirrored_reply_sync(
        self,
        recipient_email: str,
        subject: str,
        raw_rows: list,
        feedbacks: list,
        remarks: list = None,
        gateway: str = "",
        in_reply_to: str = "",
        references: str = "",
        cc_emails: list = None,
    ) -> bool:
        """Synchronous wrapper for send_mirrored_reply."""
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

        return loop.run_until_complete(
            self.send_mirrored_reply(
                recipient_email, subject, raw_rows, feedbacks,
                remarks or [], gateway, in_reply_to, references,
                cc_emails or [],
            )
        )

    def _save_to_sent_folder(self, message) -> None:
        """
        Save a copy of a sent message to the IMAP Sent folder so the mailbox
        shows a record of every reply dispatched by the system.

        Uses IMAP APPEND — non-critical, failures are logged as warnings only.
        """
        try:
            imap = imaplib.IMAP4_SSL(settings.IMAP_SERVER, settings.IMAP_PORT)
            imap.login(settings.IMAP_EMAIL, settings.IMAP_PASSWORD)

            sent_folder = settings.IMAP_SENT_FOLDER
            msg_bytes = message.as_bytes()

            # Try configured Sent folder; fall back to common Zimbra alternatives
            folders_to_try = [sent_folder, "Sent", "Sent Items", "Sent Messages", "INBOX.Sent"]
            appended = False
            for folder in folders_to_try:
                try:
                    result = imap.append(
                        folder,
                        "\\Seen",
                        imaplib.Time2Internaldate(time.time()),
                        msg_bytes,
                    )
                    if result[0] == "OK":
                        logger.info("Saved sent copy to IMAP folder: %s", folder)
                        appended = True
                        break
                except Exception:
                    continue

            if not appended:
                logger.warning("Could not save to any Sent folder; tried: %s", folders_to_try)

            imap.logout()
        except Exception as e:
            logger.warning("_save_to_sent_folder failed (non-critical): %s", e)

    def _build_mirrored_body(
        self, raw_rows: list, feedbacks: list, remarks: list = None, gateway: str = ""
    ) -> str:
        """
        Build HTML that mirrors the original complaint table column-for-column,
        then appends a colour-coded 'Feedback' column and a 'System Remarks'
        column with the full reconciliation explanation.
        """
        if not raw_rows:
            return "<p>No transactions to report.</p>"

        remarks = remarks or []
        headers = list(raw_rows[0].keys())

        # Build <th> row
        th_cells = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
        th_cells += "<th>Feedback</th>"
        th_cells += "<th>System Remarks</th>"

        # Build <tr> rows
        tbody_html = ""
        for i, row in enumerate(raw_rows):
            status = feedbacks[i] if i < len(feedbacks) else "Failed"
            remark = remarks[i] if i < len(remarks) else ""
            status_lower = status.lower()
            if status_lower == "success":
                color = "#008a2e"   # green
            elif status_lower == "hold":
                color = "#e65c00"   # orange
            else:
                color = "#c62828"   # red
            td_cells = "".join(
                f"<td>{html.escape(str(row.get(h, '')))}</td>"
                for h in headers
            )
            td_cells += (
                f'<td style="color:{color};font-weight:700;white-space:nowrap;">'
                f"{html.escape(status)}</td>"
            )
            td_cells += (
                f'<td style="font-size:12px;color:#444;min-width:200px;">'
                f"{html.escape(str(remark))}</td>"
            )
            tbody_html += f"<tr>{td_cells}</tr>\n"

        current_date = self._get_current_date()
        return f"""
<html>
<head>
  <style>
    body {{ font-family: Arial, sans-serif; line-height: 1.55; color: #222; }}
    .container {{ max-width: 1400px; margin: 0 auto; padding: 12px; }}
    p {{ margin: 8px 0; }}
    table {{ width: 100%; border-collapse: collapse; margin: 14px 0; }}
    th {{
      background-color: #466f1d; color: #fff;
      border: 1px solid #2f4f14; padding: 8px;
      text-align: center; font-weight: 700; white-space: nowrap;
    }}
    td {{ border: 1px solid #6f6f6f; padding: 8px; vertical-align: top; }}
    .note {{ margin-top: 14px; font-weight: 700; }}
    .signature p {{ margin: 2px 0; }}
  </style>
</head>
<body>
<div class="container">
  <p>Dear Concern,</p>
  <p><strong>For the successful transaction:</strong>
     This transaction is successful and applicants are receiving the next service.</p>
  <p><strong>For the failed transaction:</strong>
     The applicant also re-paid for this payment with another transaction and generated
     challan accordingly. That&apos;s why requesting to cancel and refund the transaction
     amount based on your policy.</p>
  <p class="note">Please take a look at the data below to identify the successes and failures.</p>

  <table>
    <thead><tr>{th_cells}</tr></thead>
    <tbody>{tbody_html}</tbody>
  </table>

  <div class="signature">
    <p><strong>Thanks &amp; Regards:</strong></p>
    <p>-------------------------------</p>
    <p>Preyanka Rani</p>
    <p>Machine Learning Engineer</p>
    <p>Business Automation Ltd (Pallabi Office)</p>
    <p>4-Sujat Nagar, Sujat Mansion, Level 6,</p>
    <p>Pallabi, Mirpur 12, Dhaka - 1216.</p>
    <p>Mobile: +88 01755396905</p>
    <p style="margin-top:12px;color:#666;font-size:12px;">
      This is an automated email generated on {current_date}.
    </p>
  </div>
</div>
</body>
</html>
"""

