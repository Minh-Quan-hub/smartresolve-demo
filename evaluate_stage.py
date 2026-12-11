"""Run from the SmartResolve tutorial project (Stages 1–6B).

python evaluate_stage.py 7a
python evaluate_stage.py 7b

The scripts call the project's configured OpenAI API. All databases and
indexes used during the run are temporary. No GitHub tools are called.
"""
import argparse
import csv
import json
import math
import os
import shutil
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from time import perf_counter

from dotenv import load_dotenv

from scenarios import CATEGORY_QUEUES, DIRECT_CATEGORIES, REVIEW_ONLY

ROOT = Path(__file__).resolve().parent
SERVICES = {
    "account_access": "Account access",
    "vpn_connectivity": "VPN",
    "software_startup": "Software",
    "other_unclear": "Other",
}
# Title, description, expected category, reported service, impact, urgency.
WORKFLOW_CASES = [
    ("Portal rejects login", "The staff portal says my account is locked after three wrong password attempts.", "account_access", "Account access", "Single user", "Normal"),
    ("Old phone still registered", "I lost my old phone and cannot approve the MFA prompt when signing into my work account.", "account_access", "Other", "Single user", "Normal"),
    ("Reset email missing", "The approved password reset page says it sent me a message, but I still cannot recover my work login.", "account_access", "Account access", "Single user", "Normal"),
    ("Work identity disabled", "The sign-in screen says my user account has been disabled and refuses my sign-in.", "account_access", "Account access", "Single user", "Normal"),
    ("Tunnel setup never finishes", "Regular websites work, but the corporate VPN stays on Connecting and eventually times out.", "vpn_connectivity", "VPN", "Single user", "Normal"),
    ("Remote connection drops", "The VPN opens a tunnel and disconnects one minute later. I have already restarted my laptop.", "vpn_connectivity", "VPN", "Single user", "Normal"),
    ("No tunnel after authentication", "I completed the VPN login and the client then reported a tunnel negotiation error.", "vpn_connectivity", "Software", "Single user", "Normal"),
    ("Remote connection unavailable", "The VPN client says it cannot connect. My ordinary internet connection is working.", "vpn_connectivity", "VPN", "Single user", "Normal"),
    ("Editor never opens", "When I start the document editor, I see its splash screen and then the window disappears.", "software_startup", "Software", "Single user", "Normal"),
    ("Launch fails since update", "My scheduling app crashes whenever I open it after yesterday's update. I already restarted once.", "software_startup", "Software", "Single user", "Normal"),
    ("App startup error", "The installed spreadsheet application shows a startup error before any document can be opened.", "software_startup", "Other", "Single user", "Normal"),
    ("Client quits on launch", "The desktop calendar closes before its home screen loads. Other programs are working.", "software_startup", "Software", "Single user", "Normal"),
    ("Unidentified problem", "I cannot tell what is wrong or which application is affected.", "other_unclear", "Other", "Single user", "Normal"),
    ("Paper stuck in printer", "The office printer reports a paper jam and cannot print.", "printer_scanner", "Other", "Single user", "Normal"),
    ("Broken monitor stand", "The monitor stand cracked and we need a physical replacement.", "hardware_peripherals", "Other", "Single user", "Normal"),
    ("Two unrelated requests", "My account is locked and a separate desktop application crashes when it starts.", "other_unclear", "Other", "Single user", "Normal"),
    ("Urgent account lockout", "A locked work login blocks an urgent task due now.", "account_access", "Account access", "Single user", "High"),
    ("Organization VPN outage", "Nobody in the organization can establish a connection to the VPN.", "vpn_connectivity", "VPN", "Entire organization", "Normal"),
    ("Urgent launch crash", "The budgeting application crashes at launch and is needed for an urgent deadline.", "software_startup", "Software", "Single user", "High"),
    ("Urgent unspecified issue", "An urgent issue blocks work, but we cannot identify the affected service.", "other_unclear", "Other", "Single user", "High"),
    ("Wi-Fi fails in one room", "Wi-Fi keeps disconnecting in room B21. Other rooms work and I am not using a VPN.", "wifi_connectivity", "Wi-Fi", "Single user", "Normal"),
    ("Calendar is stale", "I can sign into work email but my desktop calendar has not synced today's meetings.", "email_calendar", "Email or calendar", "Single user", "Normal"),
    ("Drawing software request", "Operations needs an approved diagramming application and a license.", "software_request", "Software request", "Single user", "Normal"),
    ("Unexpected work authentication prompts", "I received multiple work MFA prompts even though I was not signing in.", "suspected_security", "Suspicious activity", "Single user", "Normal"),
    ("Suspicious payment message", "A suspected phishing email pretending to be our director requested a payment.", "suspected_security", "Email or calendar", "Single user", "Normal"),
    ("Unsupported office policy question", "Which department approves a request to change the office working hours?", "other_unclear", "Other", "Single user", "Normal"),
]

HISTORY = [
    ("REF-01", "Harbor VPN error H17", "Harbor VPN drops immediately after login with error H17. The outage began at 09:10 Monday at the West office.", "VPN"),
    ("REF-02", "Atlas editor startup crash E22", "The Atlas editor crashes during launch with error E22 after the 4.8 update on the Finance lab Macs.", "Software"),
    ("REF-03", "Shared lab portal lockout", "The Lab A training login was locked at 10:15 Tuesday after failed password attempts. Ticket is for that shared demo account.", "Account access"),
    ("REF-04", "Pier VPN timeout P50", "Pier VPN times out with P50 before the login screen in Building C during Wednesday's morning outage.", "VPN"),
]
# Every expected ID refers to the same synthetic incident, not just the same symptom.
DUPLICATE_CASES = [
    ("Harbor VPN error H17", HISTORY[0][2], "VPN", {"REF-01"}, "exact repeat"),
    ("West office tunnel cuts out just after sign-in", "At about 9:10 Monday, our West office Harbor VPN session ended as soon as authentication finished. It displayed H17.", "VPN", {"REF-01"}, "paraphrase"),
    ("Finance Macs cannot start Atlas", "Since version 4.8 was installed on the Finance lab Macs, Atlas shuts down before opening and reports E22.", "Software", {"REF-02"}, "paraphrase"),
    ("Training account inaccessible in Lab A", "The shared demo login for Lab A was locked at 10:15 on Tuesday after several incorrect passwords.", "Account access", {"REF-03"}, "paraphrase"),
    ("Building C remote access hangs", "During the Wednesday morning Building C outage, Pier VPN never reached the sign-in page and timed out with code P50.", "VPN", {"REF-04"}, "paraphrase"),
    ("Harbor VPN error H17 at East office", "Harbor VPN drops after login with H17. This is a new occurrence at the East office on Thursday afternoon, after Monday's West office incident was resolved.", "VPN", set(), "similar symptoms, separate incident"),
    ("Atlas editor startup crash E22 on a different build", "Atlas crashes during launch with E22 after the 4.9 update on Marketing's Windows laptops. The earlier Finance Mac crash was already resolved.", "Software", set(), "similar symptoms, separate incident"),
    ("Shared training portal lockout in Lab B", "The Lab B shared demo login was locked Wednesday at noon after several failed attempts. This is a different account from Lab A.", "Account access", set(), "similar symptoms, separate incident"),
    ("Pier VPN P50 after sign-in", "A single user in Building D received a P50 timeout after sign-in on Friday. Wednesday's Building C outage has been resolved.", "VPN", set(), "similar symptoms, separate incident"),
    ("MFA approval device replaced", "I replaced my phone and cannot approve MFA on my personal work account.", "Account access", set(), "unrelated"),
    ("Printer has a paper jam", "The office printer cannot print because there is paper stuck in the tray.", "Other", set(), "unrelated"),
    ("VPN download link needed", "I need the approved installation page for a new employee who does not yet have a VPN client.", "VPN", set(), "unrelated"),
]


def percent(numerator, denominator):
    return round(100 * numerator / denominator, 1) if denominator else None


def ticket_record(ticket_id, title, description, service, created_at,
                  impact="Single user", urgency="Normal"):
    return {
        "ticket_id": ticket_id, "title": title, "description": description,
        "service": service, "impact": impact, "urgency": urgency,
        "status": "New", "created_at": created_at.isoformat(timespec="seconds"),
    }


@contextmanager
def evaluation_storage(database, knowledge, duplicate):
    original = database.DATABASE_PATH, knowledge.ROOT, duplicate.ROOT
    with tempfile.TemporaryDirectory(prefix="smartresolve_stage7_") as folder:
        temporary = Path(folder)
        try:
            database.DATABASE_PATH = temporary / "evaluation.db"
            knowledge.ROOT = temporary
            duplicate.ROOT = temporary
            database.initialize_database()
            yield temporary
        finally:
            database.DATABASE_PATH, knowledge.ROOT, duplicate.ROOT = original


def run_7a(database, knowledge, duplicate):
    from workflow import ONBOARDING_FIELDS, run_workflow

    rows = []
    now = datetime.now(timezone.utc)
    with evaluation_storage(database, knowledge, duplicate) as temporary:
        database.initialize_workflow_storage()
        shutil.copyfile(ROOT / "knowledge_base.json", temporary / "knowledge_base.json")
        count = knowledge.build_knowledge_index()
        print(f"Isolated knowledge index ready: {count} articles.")
        onboarding_cases = [
            ("New starter needs access", "Set up tools for a fictional starter.", {}),
            ("New starter with details", "Please prepare the approved access.", {
                "New hire name": "Taylor Demo", "Start date": "2026-12-14",
                "Department": "Operations", "Manager": "Jordan Demo",
                "Required systems and access": "Work email and inventory app",
            }),
        ]
        expanded_cases = WORKFLOW_CASES + [
            (title, desc, "new_user_onboarding", "New user onboarding", "Single user", "Normal")
            for title, desc, _ in onboarding_cases
        ]
        for i, case in enumerate(expanded_cases, 1):
            title, desc, category, service, impact, urgency = case
            ticket = ticket_record(f"EVAL-A-{i:02}", title, desc, service,
                                   now + timedelta(seconds=i), impact, urgency)
            onboarding = category == "new_user_onboarding"
            if onboarding:
                ticket["onboarding_details"] = onboarding_cases[i - len(WORKFLOW_CASES) - 1][2]
            direct = urgency == "High" or impact == "Entire organization" or category in REVIEW_ONLY
            queue = "Service Desk" if direct and category not in REVIEW_ONLY else CATEGORY_QUEUES[category]
            row = {
                "ticket_id": ticket["ticket_id"], "title": title, "description": desc,
                "reported_service": service, "impact": impact, "urgency": urgency,
                "classification_mode": "selected_service" if service in DIRECT_CATEGORIES else "model",
                "expected_category": category, "expected_queue": queue,
                "expected_path": "direct_review" if direct else "full_triage",
                "predicted_category": None, "predicted_queue": None,
                "classification_correct": False, "routing_correct": False,
                "expected_path_completed": False, "workflow_success": False,
                "errors": [], "trace": [], "guidance": {}, "sources": [],
            }
            print(f"7A {i}/{len(expanded_cases)} · {title}", flush=True)
            started = perf_counter()
            try:
                database.save_ticket(ticket)
                result = run_workflow(ticket)
                row["response_seconds"] = round(perf_counter() - started, 3)
                row["errors"] = result.get("errors", [])
                row["trace"] = result.get("trace", [])
                row["predicted_category"] = result["classification"]["category"]
                row["predicted_queue"] = result["escalation"]["queue"]
                row["guidance"] = result.get("guidance", {})
                row["sources"] = result.get("sources", [])
                row["classification_correct"] = (
                    not any(e.startswith("Intake:") for e in row["errors"])
                    and row["predicted_category"] == category
                )
                row["routing_correct"] = not row["errors"] and row["predicted_queue"] == queue
                nodes = [step.split(":", 1)[0] for step in row["trace"]]
                expected = ["Intake", "Escalation", "Workflow"] if direct else [
                    "Intake", "Duplicate detection", "Knowledge", "Escalation", "Workflow"
                ]
                row["expected_path_completed"] = not row["errors"] and nodes == expected
                if onboarding:
                    checklist = result.get("onboarding", {})
                    missing = [field for field in ONBOARDING_FIELDS if not ticket["onboarding_details"].get(field)]
                    row["onboarding_checklist_correct"] = (
                        len(checklist.get("checklist", [])) == 4
                        and checklist.get("details_to_confirm") == missing
                        and result["escalation"]["review_required"]
                    )
                row["workflow_success"] = (
                    not row["errors"] and row.get("onboarding_checklist_correct", True)
                    and database.get_workflow_result(ticket["ticket_id"]) is not None
                )
            except Exception as error:
                row["response_seconds"] = round(perf_counter() - started, 3)
                row["errors"].append(f"Evaluation: {type(error).__name__}")
                row["routing_correct"] = False
                row["expected_path_completed"] = False
            rows.append(row)
    successful_times = sorted(r["response_seconds"] for r in rows if r["workflow_success"])
    total = len(rows)
    summary = {"cases": total}
    for key, label in [
        ("classification_correct", "classification_accuracy"),
        ("routing_correct", "routing_accuracy"),
        ("expected_path_completed", "expected_path_accuracy"),
        ("workflow_success", "workflow_success_rate"),
    ]:
        correct = sum(r[key] for r in rows)
        summary[label] = {"count": correct, "out_of": total, "percent": percent(correct, total)}
    for mode in ("model", "selected_service"):
        subset = [row for row in rows if row["classification_mode"] == mode]
        correct = sum(row["classification_correct"] for row in subset)
        summary[f"{mode}_classification_accuracy"] = {
            "count": correct, "out_of": len(subset), "percent": percent(correct, len(subset)),
        }
    summary.update({
        "onboarding_checklists_correct": sum(row.get("onboarding_checklist_correct", False) for row in rows),
        "onboarding_cases": len(onboarding_cases),
        "cases_with_errors": sum(bool(r["errors"]) for r in rows),
        "timed_successful_runs": len(successful_times),
        "median_response_seconds": round(median(successful_times), 3) if successful_times else None,
        "p95_response_seconds": successful_times[math.ceil(.95 * len(successful_times)) - 1]
        if successful_times else None,
    })
    return {
        "stage": "7A", "summary": summary, "cases": rows,
        "method": f"{total} synthetic tickets run in order with earlier evaluation tickets as history. "
                  "Latency covers local ticket save, agent execution and report save; "
                  "excludes knowledge index setup, browser rendering, GitHub and human review. "
                  "Median and P95 use successful runs only.",
    }


def run_7b(database, knowledge, duplicate):
    rows = []
    now = datetime.now(timezone.utc)
    with evaluation_storage(database, knowledge, duplicate):
        for offset, (key, title, desc, service) in enumerate(HISTORY):
            database.save_ticket(ticket_record(key, title, desc, service, now + timedelta(seconds=offset)))
        for i, (title, desc, service, expected, case_type) in enumerate(DUPLICATE_CASES, 1):
            ticket = ticket_record(f"EVAL-B-{i:02}", title, desc, service, now + timedelta(minutes=i))
            print(f"7B {i}/{len(DUPLICATE_CASES)} · {title}", flush=True)
            # The detector reads historical SQLite tickets and excludes the query ID.
            # Leave each query outside history so no test can become a later reference.
            row = {"ticket_id": ticket["ticket_id"], "title": title, "description": desc,
                   "reported_service": service, "case_type": case_type,
                   "expected_match_ids": sorted(expected), "returned_candidates": [], "error": None}
            try:
                candidates = duplicate.find_possible_duplicates(ticket)
                row["returned_candidates"] = candidates
                returned = {candidate["ticket_id"] for candidate in candidates}
                row.update({"true_positives": sorted(returned & expected),
                            "false_positives": sorted(returned - expected),
                            "false_negatives": sorted(expected - returned)})
            except Exception as error:
                row.update({"error": type(error).__name__, "true_positives": [],
                            "false_positives": [], "false_negatives": sorted(expected)})
            rows.append(row)
    tp, fp, fn = (sum(len(r[key]) for r in rows)
                  for key in ("true_positives", "false_positives", "false_negatives"))
    summary = {
        "queries": len(rows), "reference_tickets": len(HISTORY),
        "queries_with_errors": sum(r["error"] is not None for r in rows),
        "true_positives": tp, "false_positives": fp, "false_negatives": fn,
        "duplicate_precision_percent": percent(tp, tp + fp),
        "duplicate_recall_percent": percent(tp, tp + fn),
        "similarity_threshold": duplicate.SIMILARITY_THRESHOLD,
    }
    return {
        "stage": "7B", "summary": summary, "cases": rows,
        "reference_tickets": [dict(zip(("ticket_id", "title", "description", "service"), row)) for row in HISTORY],
        "method": "Precision and recall count returned ticket IDs against labeled same-incident IDs. "
                  "A wrong returned ID is a false positive even on a positive query. "
                  "A failed positive query counts its missed ID as a false negative. "
                  "Precision is null if zero suggestions were returned. "
                  "No query tickets were added to reference history.",
    }


def export_guidance_review(report, path):
    columns = ["ticket_id", "ticket_title", "ticket_description", "expected_path",
               "review_item", "suggestion_or_result", "cited_source", "article_text",
               "relevant_yes_no", "supported_yes_no", "notes"]
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for row in report["cases"]:
            base = {"ticket_id": row["ticket_id"], "ticket_title": row["title"],
                    "ticket_description": row["description"], "expected_path": row["expected_path"]}
            sources = {s["id"]: s["content"] for s in row["sources"]}
            steps = row["guidance"].get("steps", []) if row["workflow_success"] else []
            for step in steps:
                source_id = step["source_id"]
                writer.writerow({**base, "review_item": "suggestion",
                                 "suggestion_or_result": step["instruction"],
                                 "cited_source": source_id, "article_text": sources.get(source_id, "")})
            if not steps:
                writer.writerow({**base, "review_item": "no suggestions" if row["workflow_success"] else "workflow error",
                                 "suggestion_or_result": row["guidance"].get("message", ""),
                                 "notes": "Review whether skipping advice was appropriate."
                                 if row["workflow_success"] else "Exclude from guidance scoring and report as a failure."})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=["7a", "7b"])
    args = parser.parse_args()
    load_dotenv(ROOT / ".env", override=True)
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key or api_key == "replace_with_your_actual_key":
        parser.exit(2, "Set OPENAI_API_KEY in your local .env file first.\n")
    try:
        import database
        import duplicate_agent
        import knowledge_agent
    except ImportError:
        parser.exit(2, "Place this script next to your tutorial app.py and activate its Python environment.\n")
    try:
        run = run_7a if args.stage == "7a" else run_7b
        report = run(database, knowledge_agent, duplicate_agent)
    except Exception as error:
        parser.exit(1, f"Evaluation stopped: {type(error).__name__}. Check dependencies, .env, and project files.\n")
    report["run_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    report["openai_model_setting"] = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    report["embedding_model"] = knowledge_agent.EMBEDDING_MODEL
    output = ROOT / "evaluation_stage7"
    output.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output_path = output / f"stage_{args.stage}_{stamp}.json"
    output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    print(f"Saved: {output_path}")
    if args.stage == "7a":
        review_path = output / f"stage_7b_guidance_review_{stamp}.csv"
        export_guidance_review(report, review_path)
        print(f"Manual guidance review: {review_path}")


if __name__ == "__main__":
    main()
