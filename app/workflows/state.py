"""
LangGraph workflow state definition
"""

from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field, asdict
from datetime import datetime


@dataclass
class WorkflowState:
    """State object for LangGraph workflow"""

    # Email input
    email_data: Dict[str, Any] = field(default_factory=dict)

    # Parsed data from LLM
    parsed_data: Dict[str, Any] = field(default_factory=dict)

    # Validation result
    validation_result: Dict[str, Any] = field(default_factory=dict)
    validated: bool = False

    # Reconciliation checks
    reconciliation_result: Dict[str, Any] = field(default_factory=dict)
    challan_found: bool = False
    payment_found: bool = False
    payment_history: List[Dict] = field(default_factory=list)
    client_history: List[Dict] = field(default_factory=list)
    division_status: Optional[Dict] = None

    # Decision
    decision: str = ""  # SUCCESS, FAILED, DUPLICATE, HOLD
    decision_reason: str = ""

    # Feedback email
    feedback_sent: bool = False
    feedback_sent_at: Optional[str] = None

    # Logging
    logs: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)

    # Timestamps
    created_at: str = field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now().isoformat())

    # Database reference
    log_id: Optional[int] = None

    def to_dict(self) -> Dict:
        """Convert to dictionary"""
        return asdict(self)

    def add_log(self, message: str):
        """Add log message"""
        self.logs.append(f"[{datetime.now().isoformat()}] {message}")

    def add_error(self, error: str):
        """Add error message"""
        self.errors.append(f"[{datetime.now().isoformat()}] {error}")

    def update_timestamp(self):
        """Update modified timestamp"""
        self.updated_at = datetime.now().isoformat()
