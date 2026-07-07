"""EmailAgent: Receive, keyword-filter, and triage incoming complaint emails."""

import logging
from app.workflows.state import WorkflowState
from app.services.mysql_pool import MUTATION_KEYWORDS
from app.utils.extraction_helpers import extract_email_address, find_keyword_hits

logger = logging.getLogger(__name__)


class EmailAgent:
    """Agent 1: Read email, filter by keyword relevance, reject early if irrelevant."""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        try:
            state.add_log("EmailAgent: Processing email data")

            if not state.email_data:
                state.add_error("No email data provided")
                return state

            sender_raw = state.email_data.get("from", "")
            subject = state.email_data.get("subject", "") or ""
            body = state.email_data.get("body", "") or ""
            msg_id = state.email_data.get("msg_id", "")
            message_id = state.email_data.get("message_id", "")
            cc = state.email_data.get("cc", ())

            sender = extract_email_address(sender_raw)
            state.email_data["from"] = sender

            if cc:
                state.email_data["cc"] = list(cc)

            if message_id:
                state.email_data["message_id"] = message_id

            state.add_log(f"Email received from: {sender}")
            state.add_log(f"Subject: {subject}")
            state.add_log(f"Msg-ID: {msg_id}")

            probe_text = f"{subject} {body}"
            hits = find_keyword_hits(probe_text, MUTATION_KEYWORDS)

            if not hits:
                state.add_log("No mutation/payment keywords found — marking as irrelevant")
                attachments = state.email_data.get("attachments", [])
                if attachments:
                    from app.services.email_ingest import EmailIngestService
                    svc = EmailIngestService()
                    paths = [a.get("path", "") for a in attachments if a.get("path")]
                    if paths:
                        svc.delete_attachments(paths)
                        state.add_log(f"Deleted {len(paths)} attachment(s)")
                state.add_error("Irrelevant email — no matching keywords")
                return state

            state.add_log(f"Matching keywords found: {hits}")

            gateway = state.email_data.get("_gateway", "")
            if not gateway:
                from app.utils.extraction_helpers import detect_gateway
                gateway = detect_gateway(sender, subject, body)
                state.email_data["_gateway"] = gateway
            state.add_log(f"Detected gateway: {gateway}")

            return state

        except Exception as e:
            state.add_error(f"EmailAgent error: {str(e)}")
            logger.error("EmailAgent error: %s", e)
            return state
