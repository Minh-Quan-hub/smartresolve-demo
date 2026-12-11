import streamlit as st

from github_escalation import (
    build_issue_draft,
    create_escalation,
    get_escalation,
    read_escalated_issue,
)


def display_escalation_controls(report):
    st.subheader("GitHub escalation")

    if not report:
        st.info("A saved workflow report is required.")
        return

    ticket_id = report["ticket"]["ticket_id"]
    record = get_escalation(ticket_id)

    if record:
        if record["status"] == "created":
            st.success("A GitHub issue has been created.")

            st.link_button(
                "Open GitHub issue",
                record["issue_url"],
            )

            if st.button(
                "Read latest GitHub details",
                key=f"read_issue_{ticket_id}",
            ):
                try:
                    with st.spinner("Reading through GitHub MCP..."):
                        details = read_escalated_issue(ticket_id)

                    st.json(details)

                except Exception as error:
                    st.error("The issue could not be read.")
                    st.caption(type(error).__name__)

        else:
            st.warning(
                "An earlier creation attempt is pending or "
                "uncertain. Another attempt is blocked."
            )

            st.write(
                "Check the GitHub repository for an issue "
                f"containing [SmartResolve {ticket_id}] "
                "before taking further action."
            )

        return

    if report["ticket_status"] == "Resolved":
        st.caption("This ticket is resolved.")
        return

    if report["ticket_status"] not in {"Awaiting review", "In progress"}:
        st.info(
            "This ticket has suggestions ready and is not "
            "currently awaiting escalation review."
        )
        return

    try:
        draft = build_issue_draft(report)

    except Exception as error:
        st.error("The issue draft could not be prepared.")
        st.caption(type(error).__name__)
        return

    st.write(
        "**Destination:**",
        f"{draft['owner']}/{draft['repo']}",
    )

    st.write("**Issue title:**", draft["title"])
    st.code(draft["body"], language="markdown")

    with st.form(f"approve_escalation_{ticket_id}"):
        approved = st.checkbox(
            "I reviewed this draft and approve publishing "
            "its contents to the configured GitHub repository."
        )

        create_clicked = st.form_submit_button(
            "Approve and create GitHub issue",
            type="primary",
        )

    if create_clicked:
        if not approved:
            st.warning("Review the draft and check the approval box.")
            return

        try:
            with st.spinner("Creating the issue through GitHub MCP..."):
                create_escalation(
                    ticket_id,
                    approved_draft=draft,
                    approved=approved,
                )

        except Exception as error:
            st.error(
                "Issue creation was not confirmed. Check GitHub "
                "before attempting any further action."
            )
            st.caption(type(error).__name__)

        else:
            st.rerun()
