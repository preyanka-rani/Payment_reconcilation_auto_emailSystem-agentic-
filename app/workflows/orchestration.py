"""
LangGraph workflow orchestration
"""

from langgraph.graph import StateGraph, END
from app.workflows.state import WorkflowState
from app.agents.reconciliation_agents import (
    EmailAgent,
    ParserAgent,
    ValidationAgent,
    ReconciliationAgent,
    DecisionAgent,
    LoggerAgent,
)
from app.agents.mail_agent import MailAgent
import logging

logger = logging.getLogger(__name__)


def build_workflow():
    """
    Build LangGraph workflow

    Flow:
    EmailAgent → ParserAgent → ValidationAgent →
    ReconciliationAgent → DecisionAgent → LoggerAgent → MailAgent → END
    """

    workflow = StateGraph(WorkflowState)

    # Add nodes (agents)
    workflow.add_node("email_node", EmailAgent.process)
    workflow.add_node("parser_node", ParserAgent.process)
    workflow.add_node("validation_node", ValidationAgent.process)
    workflow.add_node("reconciliation_node", ReconciliationAgent.process)
    workflow.add_node("decision_node", DecisionAgent.process)
    workflow.add_node("logger_node", LoggerAgent.process)
    workflow.add_node("mail_node", MailAgent.process)

    # Add edges (connections)
    workflow.add_edge("email_node", "parser_node")
    workflow.add_edge("parser_node", "validation_node")
    workflow.add_edge("validation_node", "reconciliation_node")
    workflow.add_edge("reconciliation_node", "decision_node")
    workflow.add_edge("decision_node", "logger_node")
    workflow.add_edge("logger_node", "mail_node")
    workflow.add_edge("mail_node", END)

    # Set entry point
    workflow.set_entry_point("email_node")

    # Compile
    return workflow.compile()


# Global workflow instance
reconciliation_workflow = build_workflow()


async def run_reconciliation_workflow(email_data: dict) -> WorkflowState:
    """
    Run the reconciliation workflow

    Args:
        email_data: Email data dictionary

    Returns:
        Final workflow state
    """
    try:
        # Initialize state
        initial_state = WorkflowState(email_data=email_data)

        logger.info(
            f"Starting workflow for email: {email_data.get('subject', 'No subject')}"
        )
        initial_state.add_log("Workflow started")

        # Run workflow
        final_state = reconciliation_workflow.invoke(initial_state)

        logger.info(f"Workflow completed with decision: {final_state.decision}")
        final_state.add_log("Workflow completed")

        return final_state

    except Exception as e:
        logger.error(f"Workflow error: {e}")
        state = WorkflowState(email_data=email_data)
        state.add_error(f"Workflow execution error: {str(e)}")
        return state


def run_workflow_sync(email_data: dict) -> WorkflowState:
    """
    Synchronous wrapper for workflow execution

    Args:
        email_data: Email data

    Returns:
        Final state
    """
    import asyncio

    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(run_reconciliation_workflow(email_data))
