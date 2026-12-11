from time import perf_counter
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from database import (
    save_classification,
    save_workflow_result,
)
from duplicate_agent import find_ticket_matches
from intake_agent import IntakeResult, classify_ticket
from knowledge_agent import suggest_troubleshooting
from scenarios import CATEGORY_QUEUES, REVIEW_ONLY


ONBOARDING_FIELDS = (
    "New hire name",
    "Start date",
    "Department",
    "Manager",
    "Required systems and access",
)


class TicketState(TypedDict, total=False):
    ticket: dict
    classification: dict
    duplicates: list
    guidance: dict
    sources: list
    escalation: dict
    onboarding: dict
    errors: list
    trace: list
    started_at: float
    elapsed_seconds: float
    status: str
    related_tickets: list


def urgent_ticket(ticket):
    return (
        ticket["urgency"] == "High"
        or ticket["impact"] == "Entire organization"
        or ticket["service"] == "Suspicious activity"
    )


def recorded_step(state, name, action, fallback):
    """Record success or an error without exposing API secrets."""
    trace = state.get("trace", [])
    errors = state.get("errors", [])

    try:
        updates = action()

        return {
            **updates,
            "trace": trace + [f"{name}: completed"],
        }

    except Exception as error:
        return {
            **fallback,
            "errors": errors + [
                f"{name}: {type(error).__name__}"
            ],
            "trace": trace + [f"{name}: failed"],
        }


def intake_agent(state):
    return recorded_step(
        state,
        "Intake",
        lambda: {
            "classification": classify_ticket(
                state["ticket"]
            ).model_dump()
        },
        {
            "classification": {
                "category": "other_unclear",
                "reason": (
                    "Classification could not be completed."
                ),
                "needs_review": True,
            }
        },
    )


def duplicate_agent(state):
    return recorded_step(
        state,
        "Duplicate detection",
        lambda: find_ticket_matches(state["ticket"]),
        {"duplicates": [], "related_tickets": []},
    )


def knowledge_agent(state):
    def retrieve_guidance():
        classification = IntakeResult(
            **state["classification"]
        )

        guidance, sources = suggest_troubleshooting(
            state["ticket"],
            classification,
        )

        return {
            "guidance": guidance.model_dump(),
            "sources": sources,
        }

    return recorded_step(
        state,
        "Knowledge",
        retrieve_guidance,
        {
            "guidance": {
                "sufficient_information": False,
                "steps": [],
                "message": (
                    "Troubleshooting could not be completed."
                ),
            },
            "sources": [],
        },
    )


def escalation_agent(state):
    ticket = state["ticket"]
    classification = state["classification"]

    category = classification["category"]
    queue = CATEGORY_QUEUES.get(category, "Service Desk")

    reasons = []

    if urgent_ticket(ticket):
        reasons.append(
            "High urgency or organization-wide impact."
        )

    if classification["needs_review"]:
        reasons.append(
            "The classification needs analyst review."
        )

    if state.get("errors"):
        reasons.append(
            "One or more processing steps failed."
        )

    if state.get("duplicates"):
        reasons.append(
            "Possible duplicates need analyst confirmation."
        )

    guidance = state.get("guidance", {})

    if (
        not urgent_ticket(ticket)
        and not classification["needs_review"]
        and not guidance.get("sufficient_information", False)
    ):
        reasons.append(
            "The knowledge agent did not provide usable guidance."
        )

    # Urgent, unclear, or failed processing goes to central triage.
    if (
        urgent_ticket(ticket)
        or classification["needs_review"]
        or state.get("errors")
    ):
        queue = "Service Desk"

    if category in REVIEW_ONLY:
        queue = CATEGORY_QUEUES[category]
    if category == "suspected_security":
        reasons.append("Contact your organization's official security channel promptly.")
    if category == "software_request":
        reasons.append("IT verifies approval, licensing, and installation eligibility.")

    onboarding = {}
    if category == "new_user_onboarding":
        details = ticket.get("onboarding_details", {})
        missing = [field for field in ONBOARDING_FIELDS if not details.get(field)]
        onboarding = {
            "details_to_confirm": missing,
            "checklist": [
                "Confirm the new hire details and start date with the manager.",
                "Approve the requested systems and access based on the employee's role.",
                "Provision the approved accounts and access through IT's authorized tools.",
                "Verify access with the new hire and record completion.",
            ],
        }
        reasons.append("IT must approve and provision new hire access.")

    return {
        **({"onboarding": onboarding} if onboarding else {}),
        "escalation": {
            "queue": queue,
            "review_required": bool(reasons),
            "priority": (
                "High" if urgent_ticket(ticket) or category == "suspected_security" else "Normal"
            ),
            "reasons": reasons or [
                "Suggestions are ready for the user to try."
            ],
        },
        "trace": state["trace"] + [
            "Escalation: completed"
        ],
    }


def workflow_agent(state):
    status = (
        "Awaiting review"
        if state["escalation"]["review_required"]
        else "Suggestions ready"
    )

    trace = state["trace"] + [
        "Workflow: results prepared"
    ]

    elapsed = round(
        perf_counter() - state["started_at"],
        3,
    )

    report = {
        key: value
        for key, value in state.items()
        if key != "started_at"
    }

    report.update({
        "status": status,
        "trace": trace,
        "elapsed_seconds": elapsed,
    })

    # Preserve the classification table from Stage 2 too.
    save_classification(
        state["ticket"]["ticket_id"],
        state["classification"],
    )

    save_workflow_result(
        state["ticket"]["ticket_id"],
        report,
    )

    return {
        "status": status,
        "trace": trace,
        "elapsed_seconds": elapsed,
    }


def route_after_intake(state):
    if (
        urgent_ticket(state["ticket"])
        or state["classification"]["needs_review"]
        or state["classification"]["category"] in REVIEW_ONLY
    ):
        return "escalation"

    return "duplicates"


def build_graph():
    graph = StateGraph(TicketState)

    graph.add_node("intake", intake_agent)
    graph.add_node("duplicates", duplicate_agent)
    graph.add_node("knowledge", knowledge_agent)
    graph.add_node("escalation", escalation_agent)
    graph.add_node("workflow", workflow_agent)

    graph.add_edge(START, "intake")

    graph.add_conditional_edges(
        "intake",
        route_after_intake,
        {
            "duplicates": "duplicates",
            "escalation": "escalation",
        },
    )

    graph.add_edge("duplicates", "knowledge")
    graph.add_edge("knowledge", "escalation")
    graph.add_edge("escalation", "workflow")
    graph.add_edge("workflow", END)

    return graph.compile()


GRAPH = build_graph()


def run_workflow(ticket):
    return GRAPH.invoke(
        {
            "ticket": ticket,
            "duplicates": [],
            "guidance": {
                "sufficient_information": False,
                "steps": [],
                "message": (
                    "Troubleshooting was skipped for direct review."
                ),
            },
            "sources": [],
            "errors": [],
            "trace": [],
            "started_at": perf_counter(),
        },
        config={"recursion_limit": 10},
    )
