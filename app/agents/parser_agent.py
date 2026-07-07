"""ParserAgent: Extract transaction data from email body/attachments with LLM fallback."""

import logging
from app.workflows.state import WorkflowState
from app.services.groq_service import GroqService
from app.utils.extraction_helpers import extract_transaction_items

logger = logging.getLogger(__name__)


class ParserAgent:
    """Agent 2: Extract transactional items via HTML table / Excel parser, fall back to LLM."""

    @staticmethod
    def process(state: WorkflowState) -> WorkflowState:
        try:
            state.add_log("ParserAgent: Extracting transaction items from email")

            email_data = state.email_data
            if not email_data.get("body") and not email_data.get("attachments"):
                state.add_error("No email body or attachments to parse")
                return state

            sender, subject, gateway, tx_rows, raw_rows = extract_transaction_items(email_data)

            state.email_data["_gateway"] = gateway

            if tx_rows:
                first = tx_rows[0]
                state.parsed_data = {
                    "transaction_id": first.transaction_id,
                    "pay_unique_id": first.mutation_invoice_no,
                    "amount": first.amount,
                    "date": first.date,
                    "gateway": gateway,
                    "sender": sender,
                    "subject": subject,
                }
                state.add_log(
                    f"Extracted {len(tx_rows)} transaction(s) from email "
                    f"(first: tx_id={first.transaction_id}, amount={first.amount})"
                )

                state.email_data["_all_tx_rows"] = [
                    {
                        "transaction_id": t.transaction_id,
                        "mutation_invoice_no": t.mutation_invoice_no,
                        "amount": t.amount,
                        "date": t.date,
                    }
                    for t in tx_rows
                ]
                state.email_data["_all_raw_rows"] = raw_rows
                return state

            state.add_log("HTML/Excel extraction yielded no rows — falling back to LLM")

            email_body = email_data.get("body", "")
            if not email_body:
                state.add_error("No email body for LLM fallback")
                return state

            groq_service = GroqService()
            parsed = groq_service.parse_email_content(email_body)

            if "error" in parsed:
                state.add_error(f"LLM parsing failed: {parsed['error']}")
                return state

            state.parsed_data = parsed
            state.add_log(
                f"LLM parsed: transaction_id={parsed.get('transaction_id')}, "
                f"amount={parsed.get('amount')}"
            )

            return state

        except Exception as e:
            state.add_error(f"ParserAgent error: {str(e)}")
            logger.error("ParserAgent error: %s", e)
            return state
