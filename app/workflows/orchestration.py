"""
LangGraph workflow orchestration — canonical definition (this IS pipeline.py).
"""

from langgraph.graph import StateGraph, END
from app.workflows.state import WorkflowState
from app.agents import (
    EmailAgent,
    ParserAgent,
    ValidationAgent,
    ReconciliationAgent,
    DecisionAgent,
    LoggerAgent,
    MailAgent,
)
import logging

logger = logging.getLogger(__name__)


def _router_after_email(state: WorkflowState) -> str:
    """If EmailAgent flagged the email as irrelevant, skip parsing + reconciliation."""
    for err in state.errors:
        if "Irrelevant email" in err or "No email data" in err:
            logger.info("Routing to logger_node (irrelevant email)")
            return "logger_node"
    return "parser_node"


def _router_after_validation(state: WorkflowState) -> str:
    """If validation failed, skip reconciliation and go straight to decision."""
    if not state.validated:
        logger.info("Routing to decision_node (validation failed)")
        return "decision_node"
    return "reconciliation_node"


def _router_after_logger(state: WorkflowState) -> str:
    """After logging, go to mail (or end if nothing to send)."""
    if state.email_data and state.email_data.get("from"):
        return "mail_node"
    return END


def build_workflow():
    """
    Build LangGraph workflow with conditional routing:

    EmailAgent ──(irrelevant?)──→ ParserAgent ──→ ValidationAgent
                                          │                     │
                                          │            (invalid?)│
                                          │                     ↓
                                          │              DecisionAgent
                                          │                     │
                                          └──→ LoggerAgent ←────┘
                                                    │
                                           (has from?)│
                                                    ↓
                                              MailAgent → END
    """
    workflow = StateGraph(WorkflowState)

    workflow.add_node("email_node", EmailAgent.process)
    workflow.add_node("parser_node", ParserAgent.process)
    workflow.add_node("validation_node", ValidationAgent.process)
    workflow.add_node("reconciliation_node", ReconciliationAgent.process)
    workflow.add_node("decision_node", DecisionAgent.process)
    workflow.add_node("logger_node", LoggerAgent.process)
    workflow.add_node("mail_node", MailAgent.process)

    workflow.set_entry_point("email_node")

    workflow.add_conditional_edges(
        "email_node",
        _router_after_email,
        {"parser_node": "parser_node", "logger_node": "logger_node"},
    )

    workflow.add_edge("parser_node", "validation_node")

    workflow.add_conditional_edges(
        "validation_node",
        _router_after_validation,
        {"reconciliation_node": "reconciliation_node", "decision_node": "decision_node"},
    )

    workflow.add_edge("reconciliation_node", "decision_node")
    workflow.add_edge("decision_node", "logger_node")

    workflow.add_conditional_edges(
        "logger_node",
        _router_after_logger,
        {"mail_node": "mail_node", END: END},
    )

    workflow.add_edge("mail_node", END)

    return workflow.compile()


reconciliation_workflow = build_workflow()


async def run_reconciliation_workflow(email_data: dict) -> WorkflowState:
    """Run the reconciliation workflow for a single email."""
    try:
        initial_state = WorkflowState(email_data=email_data)
        logger.info(
            "Starting workflow for email: %s",
            email_data.get("subject", "No subject"),
        )
        initial_state.add_log("Workflow started")
        final_state = reconciliation_workflow.invoke(initial_state)
        logger.info("Workflow completed with decision: %s", final_state.decision)
        final_state.add_log("Workflow completed")
        return final_state
    except Exception as e:
        logger.error("Workflow error: %s", e)
        state = WorkflowState(email_data=email_data)
        state.add_error(f"Workflow execution error: {str(e)}")
        return state


def run_workflow_sync(email_data: dict) -> WorkflowState:
    """Synchronous wrapper for workflow execution."""
    import asyncio
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(run_reconciliation_workflow(email_data))
