from datetime import datetime, timezone
import re
import sqlite3
from uuid import uuid4

import streamlit as st

from database import (
    get_ticket_activity,
    queue_for_review,
    get_queue_tickets,
    get_workflow_result,
    initialize_database,
    initialize_workflow_storage,
    save_ticket,
    update_analyst_review,
)
from escalation_ui import display_escalation_controls
from scenarios import TICKET_PROMPTS
from smartresolve_ui import render_overview, render_step, setup_design
from workflow import ONBOARDING_FIELDS, run_workflow, urgent_ticket


st.set_page_config(
    page_title="SmartResolve",
    page_icon="🎫",
    layout="wide",
)

initialize_database()
initialize_workflow_storage()


def display_report(report, *, queue_ticket=None):
    if not report:
        st.info("No workflow report is available. This may be an older or interrupted ticket.")
        if queue_ticket:
            display_analyst_review(queue_ticket)
            display_ticket_activity(queue_ticket, report)
        return

    classification = report["classification"]
    escalation = report["escalation"]
    onboarding = report.get("onboarding")
    guidance = report.get("guidance", {})
    steps = guidance.get("steps", [])
    priority = escalation["priority"]
    status = report["ticket_status"]
    review_required = escalation["review_required"] or status == "Awaiting review"

    if status == "Resolved":
        heading = "Resolved by IT"
        next_action = "The analyst recorded the outcome in Ticket activity."
    elif status == "In progress":
        heading = "IT review in progress"
        next_action = "An analyst has started reviewing this ticket."
    elif onboarding:
        heading = "IT review required"
        next_action = "IT confirms the request, approves access, and completes provisioning."
    elif review_required:
        heading = f"Awaiting {escalation['queue']} review"
        next_action = "A support analyst reviews the ticket and decides the next step."
    else:
        heading = "Try these steps"
        next_action = guidance.get("message") or "Follow the troubleshooting steps below."

    tone = "urgent" if priority == "High" else "review" if review_required else "ready"
    if status == "Resolved":
        tone = "ready"
    elif status == "In progress":
        tone = "progress"

    location = "queue" if queue_ticket else "submit"
    with st.container(border=True, key=f"sr_result_{tone}_{location}"):
        st.caption(f"{status} · {report['ticket']['ticket_id']}")
        st.subheader(heading)
        st.write(next_action)

        team, priority_column = st.columns(2)
        team.caption("Recommended team")
        team.write(escalation["queue"])
        priority_column.caption("Priority")
        priority_column.markdown(":red-background[High]" if priority == "High" else priority)

        if status == "Awaiting review" and not onboarding:
            for reason in escalation["reasons"]:
                st.write(f"- {reason}")

    if onboarding:
        to_confirm = onboarding["details_to_confirm"]
        if to_confirm:
            st.warning(f"IT needs to confirm: {', '.join(to_confirm)}.")

        st.subheader("IT provisioning checklist")
        for number, step in enumerate(onboarding["checklist"], start=1):
            st.write(f"{number}. {step}")

        details = report["ticket"].get("onboarding_details", {})
        if any(details.values()):
            with st.expander("New hire details"):
                for label, value in details.items():
                    if value:
                        st.text(f"{label}: {value}")

    elif steps:
        with st.container(border=True, key=f"sr_troubleshooting_{location}"):
            st.markdown("**Troubleshooting steps**")
            for number, step in enumerate(steps, start=1):
                st.write(f"{number}. {step['instruction']}")
                st.caption(f"Source: {step['source_id']}")

    if status == "Suggestions ready" and not queue_ticket:
        ticket_id = report["ticket"]["ticket_id"]
        if st.button("Still need help? Request IT review", key=f"sr_request_{ticket_id}"):
            apply_analyst_action(ticket_id, "request")

    if queue_ticket:
        display_analyst_review(queue_ticket)
        display_ticket_activity(queue_ticket, report)
        if classification["category"] != "suspected_security" and status in {
            "Awaiting review", "In progress", "Resolved"
        }:
            display_escalation_controls(report)

    if queue_ticket and not onboarding:
        display_ticket_matches(report)

    if report.get("sources"):
        with st.container(border=True, key=f"sr_sources_{location}"):
            with st.expander("Retrieved troubleshooting sources"):
                for source in report["sources"]:
                    title = source["title"]
                    content = source["content"].strip()
                    first_line, separator, body = content.partition("\n")
                    if separator and first_line.strip() == title.strip():
                        content = body.lstrip()

                    st.markdown(f"**{source['id']} · {title}**")
                    st.write(content)

    with st.container(border=True, key=f"sr_workflow_{location}"):
        with st.expander("Workflow details"):
            st.write("**Category:**", classification["category"])
            st.write("**Classification reason:**", classification["reason"])

            if review_required and not steps and guidance.get("message") and not onboarding:
                st.write(guidance["message"])

            for item in report["trace"]:
                st.write(item)

            st.write(
                "**Processing time before final storage:**",
                f"{report['elapsed_seconds']:.3f} seconds",
            )

            if report.get("errors"):
                st.write("**Recorded errors:**")
                for error in report["errors"]:
                    st.write(error)


def display_ticket_matches(report):
    candidates = report.get("duplicates", [])
    related = report.get("related_tickets", [])
    duplicate_ran = any(item.startswith("Duplicate detection:") for item in report["trace"])
    duplicate_failed = any(
        item.startswith("Duplicate detection:") for item in report.get("errors", [])
    )

    with st.expander(
        f"Ticket matches · {len(candidates)} possible duplicates · {len(related)} related"
    ):
        if not duplicate_ran:
            st.info("Duplicate detection was skipped for direct review.")
        elif duplicate_failed:
            st.warning("Duplicate detection could not be completed.")
        elif not candidates:
            st.write("No tickets met the duplicate matching rules.")

        if candidates:
            st.markdown("**Possible duplicates**")
            for candidate in candidates:
                st.text(f"{candidate['ticket_id']} · {candidate['title']}")
                st.text(candidate["description"])
                st.caption(f"Similarity score: {candidate['similarity']:.3f}")
            st.caption("Possible matches require analyst confirmation.")

        if related:
            st.markdown("**Related tickets**")
            for item in related:
                st.text(f"{item['ticket_id']} · {item['title']}")
                st.text(item["description"])
                st.caption(f"{item['reason']} · Text similarity: {item['similarity']:.3f}")


def display_analyst_review(ticket):
    ticket_id = ticket["ticket_id"]
    status = ticket["status"]

    if status in {"Awaiting review", "New", "Suggestions ready"}:
        st.subheader("Analyst review")
        if st.button("Start review", key=f"sr_start_review_{ticket_id}", type="primary"):
            apply_analyst_action(ticket_id, "start")

    elif status == "In progress":
        st.subheader("Analyst review")
        with st.form(f"sr_review_{ticket_id}", clear_on_submit=False):
            note = st.text_area(
                "Analyst note",
                max_chars=2000,
                key=f"sr_review_note_{ticket_id}",
                placeholder="Record what you checked or how the issue was resolved.",
            )
            save = st.form_submit_button("Save note")
            resolve = st.form_submit_button("Mark resolved", type="primary")

        if save or resolve:
            apply_analyst_action(ticket_id, "resolve" if resolve else "note", note)


def apply_analyst_action(ticket_id, action, note=""):
    try:
        updated = (
            queue_for_review(ticket_id)
            if action == "request"
            else update_analyst_review(ticket_id, action, note)
        )
    except ValueError as error:
        st.warning(str(error))
        return
    except sqlite3.Error:
        st.error("The review update could not be saved. Try again.")
        return

    if not updated:
        st.session_state["sr_review_notice"] = (
            "Another session changed this ticket. The latest status is shown."
        )
    if action == "start":
        st.session_state["sr_clear_review_filter"] = True
    if action == "note" and updated:
        st.session_state["sr_clear_review_note"] = f"sr_review_note_{ticket_id}"

    st.rerun()


def display_ticket_activity(ticket, report):
    events = get_ticket_activity(ticket["ticket_id"])

    with st.expander("Ticket activity", expanded=ticket["status"] in {"In progress", "Resolved"}):
        st.markdown("**Ticket submitted**")
        st.caption(ticket["created_at"])

        if report and not any(event["event"] == "Agent processed the ticket" for event in events):
            st.markdown("**Agent processed the ticket**")
            st.caption(
                f"{report['status']} · Processing time stamp unavailable for this older ticket"
            )

        for event in events:
            st.markdown(f"**{event['event']}**")
            st.caption(event["created_at"])
            if event["note"]:
                st.text(event["note"])


def high_priority_ticket(ticket):
    return ticket.get("workflow_priority") == "High" or urgent_ticket(ticket)


def display_ticket_queue(tickets):
    st.subheader("Ticket queue")
    render_overview(tickets)

    if not tickets:
        st.info("No tickets yet.")
        return

    if st.session_state.pop("sr_clear_review_filter", False):
        st.session_state["sr_filter_review"] = False

    note_key = st.session_state.pop("sr_clear_review_note", None)
    if note_key:
        st.session_state.pop(note_key, None)

    with st.container(key="sr_ticket_queue"):
        list_column, report_column = st.columns([1, 2], gap="medium")

        with list_column:
            needs_review = st.toggle("Awaiting review only", key="sr_filter_review")
            high_priority = st.toggle("High priority only", key="sr_filter_priority")
            visible_tickets = {
                ticket["ticket_id"]: ticket
                for ticket in tickets
                if (not needs_review or ticket["status"] == "Awaiting review")
                and (not high_priority or high_priority_ticket(ticket))
            }

            if not visible_tickets:
                st.info("No tickets match these filters.")
                return

            selected_id = st.session_state.get("sr_selected_ticket")
            if selected_id not in visible_tickets:
                selected_id = next(iter(visible_tickets))

            st.caption(f"Showing {len(visible_tickets)} of {len(tickets)} tickets")
            status_colors = {
                "Suggestions ready": "blue",
                "Awaiting review": "orange",
                "In progress": "violet",
                "Resolved": "green",
            }

            with st.container(key="sr_ticket_list", gap="small"):
                for ticket_id, ticket in visible_tickets.items():
                    selected = ticket_id == selected_id
                    status = ticket["status"]
                    color = status_colors.get(status, "gray")
                    row_state = "selected" if selected else "idle"
                    title = re.sub(r"([\\`*_{}\[\]()!~])", r"\\\1", ticket["title"])

                    with st.container(key=f"sr_ticket_row_{row_state}_{ticket_id}", gap=None):
                        st.button(
                            title,
                            key=f"sr_open_{ticket_id}",
                            type="tertiary",
                            icon=":material/check:" if selected else None,
                            width="stretch",
                            on_click=st.session_state.update,
                            args=({"sr_selected_ticket": ticket_id},),
                        )

                        badges = [f":{color}-badge[{status}]"]
                        if high_priority_ticket(ticket):
                            badges.append(":red-badge[High priority]")
                        st.markdown(" ".join(badges))

        with report_column:
            ticket = visible_tickets[selected_id]
            st.text(ticket["title"])
            report = get_workflow_result(selected_id)

            notice = st.session_state.pop("sr_review_notice", None)
            if notice:
                st.info(notice)

            display_report(report, queue_ticket=ticket)

            with st.expander("Original ticket"):
                st.text(ticket["description"])
                st.caption(
                    f"{ticket['service']} · {ticket['impact']} · Submitted {ticket['created_at']}"
                )


def collect_ticket_details(draft):
    st.subheader("Describe the issue")
    service = st.selectbox(
        "Affected service",
        list(TICKET_PROMPTS),
        index=list(TICKET_PROMPTS).index(draft["service"]) if draft else 0,
    )

    is_onboarding = service == "New user onboarding"
    title_prompt, description_prompt = TICKET_PROMPTS[service]
    saved_details = draft.get("onboarding_details", {}) if is_onboarding else {}

    with st.form("ticket_form"):
        title = st.text_input(
            "Ticket title",
            value=draft.get("title", ""),
            max_chars=150,
            placeholder=title_prompt,
        )

        details = {}
        if is_onboarding:
            with st.container(border=True):
                st.markdown("**New hire details**")
                st.caption("Enter what you know. IT will follow up on anything missing.")
                left, right = st.columns(2)

                for field, column in zip(ONBOARDING_FIELDS[:4], (left, right, left, right)):
                    details[field] = column.text_input(
                        field,
                        value=saved_details.get(field, ""),
                        max_chars=250,
                    ).strip()

                access_field = ONBOARDING_FIELDS[4]
                details[access_field] = st.text_input(
                    access_field,
                    value=saved_details.get(access_field, ""),
                    max_chars=250,
                    placeholder="Example: Work email, VPN, and inventory app",
                ).strip()

        description = st.text_area(
            "Additional onboarding notes (optional)" if is_onboarding else "Describe the problem",
            value=draft.get("description", ""),
            max_chars=4000,
            placeholder=description_prompt,
        )

        if not is_onboarding:
            with st.container(key="sr_triage_tip"):
                st.markdown("**What helps IT triage?**")
                st.caption(
                    "Name the affected app or device, share the exact error, "
                    "and say what you expected and already tried."
                )

        st.caption("Keep passwords, MFA codes, and sensitive files out of tickets.")
        next_step = st.form_submit_button(
            "Continue", type="primary", icon=":material/arrow_forward:"
        )

    if not next_step:
        return

    title, description = title.strip(), description.strip()

    if len(title) < 3:
        st.error("Enter a title with at least 3 characters.")
        return

    if not is_onboarding and len(description) < 10:
        st.error("Enter a description with at least 10 characters.")
        return

    st.session_state.sr_ticket_draft = {
        **draft,
        "title": title,
        "description": description,
        "service": service,
        "onboarding_details": details,
    }
    st.session_state.sr_ticket_step = 2
    st.rerun()


def collect_impact(draft):
    st.subheader("Set impact and urgency")
    st.text(draft["title"])
    st.caption(draft["service"])

    impact_options = ["Single user", "Multiple users", "Entire organization"]
    urgency_options = ["Normal", "High"]

    with st.form("ticket_impact_form", enter_to_submit=False):
        impact_column, urgency_column = st.columns(2)
        impact = impact_column.selectbox(
            "Who is affected?",
            impact_options,
            index=impact_options.index(draft.get("impact", "Single user")),
        )
        urgency = urgency_column.selectbox(
            "Urgency",
            urgency_options,
            index=urgency_options.index(draft.get("urgency", "Normal")),
            help="Choose High when critical work is blocked and needs immediate review.",
        )

        submitted = st.form_submit_button("Submit ticket", type="primary", icon=":material/send:")
        back = st.form_submit_button("Back to issue details", icon=":material/arrow_back:")

    if back:
        st.session_state.sr_ticket_draft = {**draft, "impact": impact, "urgency": urgency}
        st.session_state.sr_ticket_step = 1
        st.rerun()

    if submitted:
        create_ticket(draft, impact, urgency)


def create_ticket(draft, impact, urgency):
    description = draft["description"]
    details = draft["onboarding_details"]

    ticket = {
        "ticket_id": f"SR-{uuid4().hex[:12].upper()}",
        "title": draft["title"],
        "description": description,
        "service": draft["service"],
        "impact": impact,
        "urgency": urgency,
        "status": "New",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }

    if draft["service"] == "New user onboarding":
        recorded_details = "\n".join(f"{field}: {value}" for field, value in details.items() if value)
        ticket["description"] = (
            "\n\n".join(part for part in (description, recorded_details) if part)
            or "New user onboarding requested."
        )
        ticket["onboarding_details"] = details

    try:
        save_ticket(ticket)
    except Exception as error:
        st.error("The ticket could not be saved.")
        st.caption(type(error).__name__)
        return

    ticket_id = ticket["ticket_id"]
    st.session_state.last_ticket_id = ticket_id
    st.session_state.pop("sr_ticket_draft", None)
    st.session_state.pop("sr_ticket_step", None)

    try:
        with st.spinner("Preparing your ticket for IT…"):
            run_workflow(ticket)
    except Exception:
        try:
            queue_for_review(ticket_id, "Agent processing was interrupted.")
        except sqlite3.Error:
            st.session_state.sr_receipt_warning = "IT can still open and review your saved ticket."
        else:
            st.session_state.sr_receipt_warning = (
                "Automated triage was interrupted. Your ticket is available for IT review."
            )

    st.rerun()


def display_receipt(ticket_id):
    with st.container(key="sr_receipt", border=True):
        st.success("Ticket saved")
        st.caption(ticket_id)

        warning = st.session_state.get("sr_receipt_warning")
        if warning:
            st.warning(warning)

        queue, another = st.columns(2)
        queue.button(
            "View in ticket queue",
            icon=":material/arrow_forward:",
            type="primary",
            on_click=st.session_state.update,
            args=({
                "sr_active_tab": "Ticket queue",
                "sr_selected_ticket": ticket_id,
                "sr_filter_review": False,
                "sr_filter_priority": False,
            },),
        )

        if another.button("Create another ticket", icon=":material/add:"):
            st.session_state.pop("last_ticket_id", None)
            st.session_state.pop("sr_receipt_warning", None)
            st.rerun()

    display_report(get_workflow_result(ticket_id))


setup_design()
tickets = get_queue_tickets()

submit_tab, queue_tab = st.tabs(
    ["Submit a ticket", "Ticket queue"],
    key="sr_active_tab",
    on_change="rerun",
)

with submit_tab:
    last_id = st.session_state.get("last_ticket_id")

    if last_id:
        display_receipt(last_id)
    else:
        step = st.session_state.get("sr_ticket_step", 1)
        draft = st.session_state.get("sr_ticket_draft", {})

        with st.container(key="sr_request", border=True):
            render_step(step)
            if step == 1:
                collect_ticket_details(draft)
            else:
                collect_impact(draft)

with queue_tab:
    display_ticket_queue(tickets)