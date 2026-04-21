"""
IMAP Email ingestion service
"""

import logging
from imap_tools import MailBox, A
from app.utils.config import get_settings
from typing import List, Dict, Optional
import os
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)
settings = get_settings()


class EmailIngestService:
    """Service for reading emails from IMAP"""

    def __init__(self):
        self.imap_server = settings.IMAP_SERVER
        self.imap_port = settings.IMAP_PORT
        self.imap_email = settings.IMAP_EMAIL
        self.imap_password = settings.IMAP_PASSWORD
        self.inbox_name = settings.IMAP_INBOX

    def connect(self) -> MailBox:
        """
        Create IMAP connection

        Returns:
            MailBox object
        """
        try:
            mailbox = MailBox(self.imap_server, self.imap_port)
            mailbox.login(self.imap_email, self.imap_password)
            logger.info(f"Connected to {self.imap_server}")
            return mailbox
        except Exception as e:
            logger.error(f"Failed to connect to IMAP: {e}")
            raise

    def fetch_unread_emails(self, limit: int = 10) -> List[Dict]:
        """
        Fetch unread emails from inbox

        Args:
            limit: Maximum emails to fetch

        Returns:
            List of email data dictionaries
        """
        try:
            mailbox = self.connect()
            emails = []

            # Get unread emails
            msg_ids = mailbox.search(A(unseen=True))[:limit]

            for msg_id in msg_ids:
                msg = mailbox.fetch(msg_id)[0]

                email_data = {
                    "msg_id": msg_id,
                    "from": msg.from_,
                    "to": msg.to,
                    "subject": msg.subject,
                    "date": msg.date,
                    "body": msg.text or msg.html,
                    "attachments": [],
                }

                # Handle attachments
                if msg.attachments:
                    for attachment in msg.attachments:
                        attachment_path = self._save_attachment(
                            attachment.filename, attachment.payload
                        )
                        email_data["attachments"].append(
                            {
                                "filename": attachment.filename,
                                "path": attachment_path,
                                "size": len(attachment.payload),
                            }
                        )

                emails.append(email_data)
                logger.info(f"Fetched email: {msg.subject} from {msg.from_}")

            mailbox.logout()
            return emails

        except Exception as e:
            logger.error(f"Error fetching emails: {e}")
            return []

    def fetch_emails_since(self, hours: int = 1) -> List[Dict]:
        """
        Fetch emails from the last N hours

        Args:
            hours: Number of hours to look back

        Returns:
            List of email data
        """
        try:
            mailbox = self.connect()
            emails = []

            # Calculate date
            since_date = datetime.now() - timedelta(hours=hours)

            # Get emails since date
            msg_ids = mailbox.search(A(date_gte=since_date))

            for msg_id in msg_ids:
                msg = mailbox.fetch(msg_id)[0]

                email_data = {
                    "msg_id": msg_id,
                    "from": msg.from_,
                    "to": msg.to,
                    "subject": msg.subject,
                    "date": msg.date,
                    "body": msg.text or msg.html,
                    "attachments": [],
                }

                # Handle attachments
                if msg.attachments:
                    for attachment in msg.attachments:
                        attachment_path = self._save_attachment(
                            attachment.filename, attachment.payload
                        )
                        email_data["attachments"].append(
                            {
                                "filename": attachment.filename,
                                "path": attachment_path,
                                "size": len(attachment.payload),
                            }
                        )

                emails.append(email_data)

            mailbox.logout()
            return emails

        except Exception as e:
            logger.error(f"Error fetching emails since: {e}")
            return []

    def _save_attachment(self, filename: str, payload: bytes) -> str:
        """
        Save attachment to disk

        Args:
            filename: Original filename
            payload: File content

        Returns:
            Path to saved file
        """
        try:
            attachment_dir = "attachments"
            os.makedirs(attachment_dir, exist_ok=True)

            # Create unique filename
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filepath = os.path.join(attachment_dir, f"{timestamp}_{filename}")

            with open(filepath, "wb") as f:
                f.write(payload)

            logger.info(f"Attachment saved: {filepath}")
            return filepath

        except Exception as e:
            logger.error(f"Error saving attachment: {e}")
            return ""

    def mark_as_read(self, msg_id):
        """
        Mark email as read

        Args:
            msg_id: Message ID
        """
        try:
            mailbox = self.connect()
            mailbox.flag([msg_id], ["\Seen"], True)
            mailbox.logout()
            logger.info(f"Marked email {msg_id} as read")
        except Exception as e:
            logger.error(f"Error marking email as read: {e}")

    def move_to_folder(self, msg_id, folder: str):
        """
        Move email to a folder

        Args:
            msg_id: Message ID
            folder: Destination folder
        """
        try:
            mailbox = self.connect()
            mailbox.move([msg_id], folder)
            mailbox.logout()
            logger.info(f"Moved email {msg_id} to {folder}")
        except Exception as e:
            logger.error(f"Error moving email: {e}")
