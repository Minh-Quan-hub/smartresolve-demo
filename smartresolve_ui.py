"""Presentation for the SmartResolve help desk."""
from pathlib import Path

import streamlit as st

STYLE_PATH = Path(__file__).resolve().parent / "assets" / "styles.css"


def setup_design():
    st.html(f"<style>{STYLE_PATH.read_text(encoding='utf-8')}</style>")
    st.html("""
    <header class="sr-brand">
        <span class="sr-mark" aria-hidden="true"><i></i><i></i><i></i><i></i></span>
        <span>SmartResolve <small>IT help desk</small></span>
    </header>
    <section class="sr-hero" aria-labelledby="sr-hero-title">
        <div class="sr-hero-copy">
            <h1 id="sr-hero-title">How can we<br>help?</h1>
            <p>Tell us what’s happening. We’ll suggest a next step or get your ticket ready for IT review.</p>
        </div>
        <div class="sr-art" aria-hidden="true">
            <div class="sr-orbit"></div><div class="sr-orbit sr-orbit-back"></div>
            <div class="sr-ticket-art">
                <span class="sr-ticket-icon">›_</span>
                <span class="sr-line"></span><span class="sr-line sr-line-short"></span>
                <div class="sr-ticket-dots"><i></i><i></i><i></i></div>
            </div>
            <div class="sr-check-art">✓</div>
            <i class="sr-spark sr-spark-a"></i><i class="sr-spark sr-spark-b"></i>
        </div>
    </section>
    """)
    return st.empty()


def render_step(step):
    first = ' aria-current="step"' if step == 1 else ""
    second = ' aria-current="step"' if step == 2 else ""
    st.html(f"""
    <ol class="sr-steps" aria-label="Ticket progress">
        <li{first}><span aria-hidden="true">{'✓' if step == 2 else '1'}</span> Issue details</li>
        <li{second}><span aria-hidden="true">2</span> Impact &amp; urgency</li>
    </ol>
    """)

def render_overview(tickets):
    with st.container(border=True, key="sr_overview"):
        st.subheader("Queue at a glance")
        total, awaiting, ready = st.columns(3, gap="medium")

        total.metric("Total tickets", len(tickets))
        awaiting.metric(
            "Awaiting review",
            sum(ticket.get("status") == "Awaiting review" for ticket in tickets),
        )
        ready.metric(
            "Suggestions ready",
            sum(ticket.get("status") == "Suggestions ready" for ticket in tickets),
        )