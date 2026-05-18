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
            # imap-tools MailBox does not provide search(); fetch with criteria.
            for msg in mailbox.fetch(A(seen=False), limit=limit, mark_seen=False):
                email_data = self._message_to_dict(msg)
                emails.append(email_data)
                logger.info(f"Fetched unread email: {msg.subject} from {msg.from_}")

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

            # Fetch messages from date range.
            for msg in mailbox.fetch(
                A(date_gte=since_date.date()),
                mark_seen=False,
            ):
                email_data = self._message_to_dict(msg)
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

    def _message_to_dict(self, msg) -> Dict:
        """Convert imap-tools message object to API dict format."""
        # Extract Message-ID header for reply threading
        raw_msg_id = msg.headers.get("message-id", [""])[0].strip()
        email_data = {
            "msg_id": str(msg.uid),
            "message_id": raw_msg_id,  # e.g. <abc123@mail.gmail.com>
            "from": msg.from_,
            "to": msg.to,
            "cc": msg.cc,  # tuple of CC addresses (may be empty)
            "subject": msg.subject,
            "date": msg.date,
            "body": msg.html or msg.text,
            "attachments": [],
        }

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

        return email_data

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

    def delete_attachments(self, attachment_paths: List[str]) -> None:
        """
        Delete temporary attachment files from disk after processing.

        Args:
            attachment_paths: List of file paths returned by ``_save_attachment``.
        """
        for path in attachment_paths:
            if not path:
                continue
            try:
                if os.path.isfile(path):
                    os.remove(path)
                    logger.info("Attachment deleted | path=%s", path)
                else:
                    logger.debug(
                        "Attachment not found (already deleted?) | path=%s", path
                    )
            except Exception as exc:
                logger.error(
                    "Failed to delete attachment | path=%s | error=%s", path, exc
                )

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
