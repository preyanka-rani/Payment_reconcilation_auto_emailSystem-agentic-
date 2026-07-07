import asyncio

from app.api import routes
from app.api.schemas import FullPipelineRequest, ReconcileTransactionResponse


def test_full_pipeline_endpoint_processes_unread_email_and_sends_feedback(monkeypatch):
    fake_email = {
        "msg_id": "1",
        "from": "sender@example.com",
        "subject": "Payment complaint",
        "body": """
            <table>
                <tr>
                    <th>TXN_ID</th><th>REF_1</th><th>TXN Amount</th><th>Transaction_Date & Time</th>
                </tr>
                <tr>
                    <td>7586EG9F</td><td>7718950921</td><td>1111.11</td><td>16-APR-26 03.31.37.000000 PM</td>
                </tr>
            </table>
        """,
    }

    class FakeIngestService:
        def __init__(self, *args, **kwargs):
            self.marked = []

        def fetch_unread_emails(self, limit=10):
            return [fake_email]

        def mark_as_read(self, msg_id):
            self.marked.append(msg_id)

        def delete_attachments(self, paths):
            pass

    class FakeEmailSendService:
        def __init__(self, *args, **kwargs):
            self.sent = []

        async def send_mirrored_reply(
            self, recipient_email, subject, raw_rows, feedbacks,
            remarks=None, gateway="", in_reply_to="", references="",
            cc_emails=None,
        ):
            self.sent.append({
                "recipient_email": recipient_email,
                "subject": subject,
                "raw_rows": raw_rows,
                "feedbacks": feedbacks,
            })
            return True

        async def send_feedback_email(
            self, recipient_email, subject, feedback_data, html_body=None
        ):
            self.sent.append({
                "recipient_email": recipient_email,
                "subject": subject,
                "feedback_data": feedback_data,
            })
            return True

    def fake_reconcile_transaction(transaction_id: str, mutation_invoice_no: str):
        return ReconcileTransactionResponse(
            transaction_id=transaction_id,
            mutation_invoice_no=mutation_invoice_no,
            status="Success",
            reconciliation_source="pg_service.challan",
            message="Transaction found and verified successfully in challan table.",
        )

    monkeypatch.setattr("app.services.pipeline_service.EmailIngestService", FakeIngestService)
    monkeypatch.setattr("app.services.pipeline_service.EmailSendService", FakeEmailSendService)
    monkeypatch.setattr("app.services.pipeline_service.reconcile_transaction", fake_reconcile_transaction)

    response = asyncio.run(
        routes.full_pipeline_endpoint(
            FullPipelineRequest(
                email_address="preyankaranisarkar@gmail.com",
                limit=10,
            )
        )
    )

    assert response.status == "success"
    assert str(response.recipient_email) == "preyankaranisarkar@gmail.com"
    assert response.fetched_emails_count == 1
    assert response.processed_transactions_count == 1
    assert response.feedback_emails_sent == 1
    assert response.data[0].transactions[0].status == "Success"
