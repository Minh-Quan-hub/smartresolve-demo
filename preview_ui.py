"""Standalone visual preview. Synthetic display data; no API or database access."""
import streamlit as st
from smartresolve_ui import setup_design, render_overview

st.set_page_config(page_title="SmartResolve | Design preview", page_icon="🎫", layout="wide")
overview = setup_design()
st.caption("DESIGN PREVIEW · Illustrative data only · No API calls or external actions")

submit_tab, queue_tab = st.tabs(["Submit a ticket", "Ticket queue"])
with submit_tab:
    left, right = st.columns([2, 1], gap="large")
    with left:
        st.subheader("What can we help with?")
        st.caption("A few details help us find a useful next step.")
        with st.form("preview_ticket_form"):
            st.text_input("Ticket title", placeholder="VPN disconnects after sign-in")
            st.text_area("Describe the problem", placeholder="What happened? Include error messages and what you already tried.")
            a, b = st.columns(2)
            a.selectbox("Affected service", ["VPN", "Account access", "Software", "Other"])
            b.selectbox("Who is affected?", ["Single user", "Multiple users", "Entire organization"])
            st.selectbox("Urgency", ["Normal", "High"])
            if st.form_submit_button("Submit ticket", type="primary"):
                st.success("Preview interaction complete. No ticket was saved.")
    with right:
        with st.container(border=True):
            st.markdown("#### Helpful details")
            st.markdown("- What were you trying to do?\n- What happened instead?\n- What have you already tried?")
            st.caption("Never include passwords or security codes.")
        st.info("You review any proposed GitHub escalation before it is published.")
with queue_tab:
    st.subheader("Your support queue")
    st.dataframe([
        {"Ticket": "DEMO-01", "Title": "VPN disconnects after sign-in", "Status": "Awaiting review"},
        {"Ticket": "DEMO-02", "Title": "Application closes at startup", "Status": "Suggestions ready"},
    ], hide_index=True, width="stretch")

with overview.container():
    render_overview([
        {"status": "Awaiting review"},
        {"status": "Suggestions ready"},
    ])
