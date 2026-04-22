"""
FastAPI schemas and models
"""

from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List, Dict, Any
from datetime import datetime
from enum import Enum


class DecisionEnum(str, Enum):
    """Decision status"""

    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    DUPLICATE = "DUPLICATE"
    HOLD = "HOLD"


class ProcessEmailRequest(BaseModel):
    """Request to process an email"""

    from_email: EmailStr
    subject: str
    body: str
    attachments: Optional[List[str]] = []


class ParsedDataResponse(BaseModel):
    """Parsed email data"""

    transaction_id: Optional[str] = None
    pay_unique_id: Optional[str] = None
    amount: Optional[float] = None
    currency: Optional[str] = "INR"
    sender_name: Optional[str] = None
    sender_email: Optional[str] = None


class ValidationResultResponse(BaseModel):
    """Validation result"""

    is_valid: bool
    missing_fields: List[str] = []
    errors: List[str] = []


class ReconciliationLogResponse(BaseModel):
    """Reconciliation log entry"""

    id: Optional[int]
    email_from: str
    email_subject: str
    decision: DecisionEnum
    decision_reason: str
    parsed_data: Dict[str, Any]
    feedback_sent: bool
    created_at: datetime
    updated_at: datetime


class ProcessingResultResponse(BaseModel):
    """Processing result response"""

    success: bool
    decision: DecisionEnum
    log_id: Optional[int]
    feedback_sent: bool
    logs: List[str] = []
    errors: List[str] = []


class TaskStatusResponse(BaseModel):
    """Task status response"""

    task_id: str
    status: str
    result: Optional[Dict] = None


class StatisticsResponse(BaseModel):
    """System statistics"""

    total_processed: int
    success_count: int
    failed_count: int
    duplicate_count: int
    hold_count: int
    feedback_sent_count: int


class HealthCheckResponse(BaseModel):
    """Health check response"""

    status: str
    database: str
    celery: str
    timestamp: datetime


class ComplaintTransactionResponse(BaseModel):
    """Required transaction fields for complaint output."""

    ticket_id: Optional[str] = None
    transaction_id: Optional[str] = None
    mutation_invoice_no: Optional[str] = None
    amount: Optional[float] = None
    date: Optional[str] = None
    payee_mobile_no: Optional[str] = None
    merchant_name: Optional[str] = None
    merchant_no: Optional[str] = None
    ref_1: Optional[str] = None
    reconciled_status: Optional[str] = None
    claim_type: Optional[str] = None


class ComplaintEmailResponse(BaseModel):
    """Single email complaint group output."""

    gateway: str
    email_subject: str
    sender: str
    transactions: List[ComplaintTransactionResponse] = []


class UnreadComplaintFetchResponse(BaseModel):
    """Unread complaint extraction response."""

    status: str
    message: str
    total_transactions_found: int
    data: List[ComplaintEmailResponse] = []


class ReconcileTransactionRequest(BaseModel):
    """Input for step-2 reconciliation endpoint."""

    transaction_id: str
    mutation_invoice_no: str

    class Config:
        extra = "forbid"


class ReconcileTransactionResponse(BaseModel):
    """Output for step-2 reconciliation endpoint."""

    transaction_id: Optional[str] = None
    mutation_invoice_no: str
    status: str
    reconciliation_source: str
    message: str


class FullPipelineRequest(BaseModel):
    """Input for the full end-to-end pipeline endpoint."""

    email_address: EmailStr
    limit: int = Field(default=10, ge=1, le=100)

    class Config:
        extra = "forbid"


class FullPipelineTransactionResponse(ComplaintTransactionResponse):
    """Parsed complaint transaction plus reconciliation result."""

    status: str
    reconciliation_source: str
    message: str
    feedback_sent: bool = False


class FullPipelineEmailResponse(BaseModel):
    """Processed unread email and all reconciled transactions."""

    msg_id: Optional[str] = None
    sender: str
    email_subject: str
    gateway: str
    transactions: List[FullPipelineTransactionResponse] = []


class FullPipelineResponse(BaseModel):
    """Output for the full end-to-end pipeline endpoint."""

    status: str
    recipient_email: EmailStr
    fetched_emails_count: int
    processed_transactions_count: int
    feedback_emails_sent: int
    data: List[FullPipelineEmailResponse] = []
    errors: List[str] = []
