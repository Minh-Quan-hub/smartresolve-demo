"""Repeatable rubric smoke checks with no live OpenAI or GitHub calls."""
import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx2
from streamlit.testing.v1 import AppTest

import database
import duplicate_agent
import github_escalation
import github_mcp
import knowledge_agent
import workflow
from intake_agent import IntakeResult
from knowledge_agent import KnowledgeResult, TroubleshootingStep


class SubmissionChecks(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        db = Path(folder) / "test.db"
        self.enterContext(patch.object(database, "DATABASE_PATH", db))
        self.enterContext(patch.object(github_escalation, "DATABASE_PATH", db))
        database.initialize_database()
        database.initialize_workflow_storage()

    def submit(self, service, urgency="Normal", impact="Single user", details=None):
        ticket = {
            "ticket_id": "SR-TEST", "title": "Set up tools for Taylor Demo",
            "description": "Synthetic support request for the classroom check.",
            "service": service, "urgency": urgency, "impact": impact, "status": "New",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        if details is not None:
            ticket["onboarding_details"] = details
        database.save_ticket(ticket)
        workflow.run_workflow(ticket)
        return database.get_workflow_result(ticket["ticket_id"])

    def test_onboarding_missing_details_and_resolution(self):
        report = self.submit("New user onboarding", details={"Department": "Operations"})
        self.assertEqual(report["classification"]["category"], "new_user_onboarding")
        self.assertEqual(report["escalation"]["queue"], "Identity and Access")
        self.assertEqual(report["status"], "Awaiting review")
        self.assertEqual(len(report["onboarding"]["checklist"]), 4)
        self.assertIn("Required systems and access", report["onboarding"]["details_to_confirm"])
        self.assertNotIn("Department", report["onboarding"]["details_to_confirm"])
        self.assertFalse(report["errors"])
        self.assertTrue(database.update_analyst_review("SR-TEST", "start"))
        self.assertTrue(database.update_analyst_review("SR-TEST", "resolve", "Synthetic check completed."))
        self.assertEqual(database.get_workflow_result("SR-TEST")["ticket_status"], "Resolved")
        self.assertGreaterEqual(len(database.get_ticket_activity("SR-TEST")), 3)

    def test_ui_onboarding_from_form(self):
        app = AppTest.from_file(str(Path(__file__).with_name("app.py"))).run()
        self.assertFalse(app.exception)
        next(w for w in app.selectbox if w.label == "Affected service").select("New user onboarding").run()
        next(w for w in app.text_input if w.label == "Ticket title").set_value("New starter demo")
        next(w for w in app.button if w.label == "Continue").click().run()
        next(w for w in app.button if w.label == "Submit ticket").click().run()
        self.assertFalse(app.exception)
        next(w for w in app.button if w.label == "View in ticket queue").click().run()
        self.assertFalse(app.exception)
        self.assertTrue(any("IT provisioning checklist" in w.value for w in app.subheader))

    def test_supported_incident_paths_with_controlled_provider_results(self):
        routes = [
            ("Account access", "account_access", "Identity and Access"),
            ("VPN", "vpn_connectivity", "Infrastructure and Applications"),
            ("Software", "software_startup", "Infrastructure and Applications"),
            ("Wi-Fi", "wifi_connectivity", "Infrastructure and Applications"),
            ("Email or calendar", "email_calendar", "Infrastructure and Applications"),
            ("Printer or scanner", "printer_scanner", "Endpoint Support"),
            ("Hardware or peripherals", "hardware_peripherals", "Endpoint Support"),
        ]
        for service, category, queue in routes:
            with self.subTest(service=service), tempfile.TemporaryDirectory() as folder:
                db = Path(folder) / "scenario.db"
                source = {"id": "KB-MOCK", "title": "Synthetic test source", "content": "Record the error."}
                reply = KnowledgeResult(
                    sufficient_information=True, message="Example step",
                    steps=[TroubleshootingStep(instruction="Record the error.", source_id="KB-MOCK")],
                )
                with (
                    patch.object(database, "DATABASE_PATH", db),
                    patch.object(workflow, "classify_ticket", return_value=IntakeResult(
                        category=category, reason="Controlled provider result", needs_review=False)),
                    patch.object(workflow, "suggest_troubleshooting", return_value=(reply, [source])),
                ):
                    database.initialize_database()
                    database.initialize_workflow_storage()
                    report = self.submit(service)
                self.assertEqual(report["escalation"]["queue"], queue)
                self.assertEqual(report["status"], "Suggestions ready")
                self.assertEqual(report["guidance"]["steps"][0]["source_id"], "KB-MOCK")
                self.assertFalse(report["errors"])

    def test_matching_vpn_incident_is_distinct_from_similar_incident(self):
        common = {
            "service": "VPN", "impact": "Single user", "urgency": "Normal", "status": "New",
            "created_at": "2026-11-30T15:00:00+00:00",
        }
        same = "VPN dropped in Lab A Tuesday at 9:15 AM. VPN-410. Incident ID: VPN-308."
        different = "VPN dropped in Lab B Tuesday at 9:15 AM. VPN-410. Incident ID: VPN-309."
        database.save_ticket({**common, "ticket_id": "SR-MATCH", "title": "First VPN report", "description": same})
        database.save_ticket({**common, "ticket_id": "SR-OTHER", "title": "Separate VPN report", "description": different})
        database.save_ticket({**common, "ticket_id": "SR-PRIVATE", "title": "Security ticket", "description": same})
        database.save_classification("SR-PRIVATE", {"category": "suspected_security"})
        incoming = {**common, "ticket_id": "SR-INCOMING", "title": "Second VPN report", "description": same}
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(duplicate_agent, "ROOT", Path(folder)),
            patch.object(duplicate_agent, "get_openai_client", return_value=object()),
            patch.object(duplicate_agent, "embed_texts", side_effect=lambda _, texts: [[1.0, 0.0]] * len(texts)),
        ):
            result = duplicate_agent.find_ticket_matches(incoming)
        self.assertEqual([match["ticket_id"] for match in result["duplicates"]], ["SR-MATCH"])
        self.assertEqual([match["ticket_id"] for match in result["related_tickets"]], ["SR-OTHER"])

    def test_knowledge_index_retrieval_and_citation_validation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(__file__).parent
            local = Path(folder)
            (local / "knowledge_base.json").write_bytes((root / "knowledge_base.json").read_bytes())
            provider = Mock()
            def fake_embeddings(**options):
                embeddings = []
                for index, query in enumerate(options["input"]):
                    vector = [1.0, 0.0] if "vpn" in query.lower() else [0.0, 1.0]
                    embeddings.append(SimpleNamespace(index=index, embedding=vector))
                return SimpleNamespace(data=embeddings)

            provider.embeddings.create.side_effect = fake_embeddings
            source = TroubleshootingStep(instruction="Check whether ordinary websites load.", source_id="KB-VPN-001")
            provider.responses.parse.return_value = SimpleNamespace(
                status="completed",
                output_parsed=KnowledgeResult(sufficient_information=True, steps=[source], message="Try this step."),
            )
            ticket = {"title": "VPN disconnection", "description": "VPN closes; ordinary sites still work."}
            classification = IntakeResult(category="vpn_connectivity", reason="Test fixture", needs_review=False)
            with (
                patch.object(knowledge_agent, "ROOT", local),
                patch.object(knowledge_agent, "get_openai_client", return_value=provider),
            ):
                self.assertEqual(knowledge_agent.build_knowledge_index(), 8)
                guidance, sources = knowledge_agent.suggest_troubleshooting(ticket, classification)
                self.assertEqual(sources[0]["id"], "KB-VPN-001")
                self.assertEqual({article["id"] for article in sources}, {"KB-VPN-001", "KB-GENERAL-001"})
                self.assertEqual(guidance.steps[0].source_id, sources[0]["id"])
                request = provider.responses.parse.call_args.kwargs["input"][1]["content"]
                self.assertEqual(json.loads(request)["sources"][0]["id"], "KB-VPN-001")
                source.source_id = "KB-NOT-IN-INDEX"
                with self.assertRaisesRegex(RuntimeError, "invalid source"):
                    knowledge_agent.suggest_troubleshooting(ticket, classification)

    def test_unclear_and_urgent_bypass_knowledge(self):
        for urgency, category, needs_review in [("Normal", "other_unclear", True), ("High", "software_startup", False)]:
            with self.subTest(urgency=urgency), tempfile.TemporaryDirectory() as folder:
                with (
                    patch.object(database, "DATABASE_PATH", Path(folder) / "review.db"),
                    patch.object(workflow, "classify_ticket", return_value=IntakeResult(
                        category=category, reason="Controlled provider result", needs_review=needs_review)),
                    patch.object(workflow, "suggest_troubleshooting") as knowledge,
                ):
                    database.initialize_database()
                    database.initialize_workflow_storage()
                    report = self.submit("Other", urgency=urgency)
                    knowledge.assert_not_called()
                self.assertEqual(report["escalation"]["queue"], "Service Desk")
                self.assertEqual(report["status"], "Awaiting review")

    def test_direct_requests_stay_local_and_security_cannot_publish(self):
        with (
            patch("intake_agent.OpenAI") as provider,
            patch.object(workflow, "suggest_troubleshooting") as knowledge,
            patch.object(workflow, "find_ticket_matches") as duplicate,
        ):
            security = self.submit("Suspicious activity")
            provider.assert_not_called()
            knowledge.assert_not_called()
            duplicate.assert_not_called()
        self.assertEqual(security["escalation"]["queue"], "Security")
        self.assertEqual(security["escalation"]["priority"], "High")
        self.assertEqual(security["ticket_status"], "Awaiting review")
        with (
            patch.object(github_escalation, "call_issue_tool") as tool,
            self.assertRaisesRegex(ValueError, "not eligible"),
        ):
            github_escalation.create_escalation("SR-TEST", {}, approved=True)
        tool.assert_not_called()

        with tempfile.TemporaryDirectory() as folder, patch.object(database, "DATABASE_PATH", Path(folder) / "software.db"):
            database.initialize_database()
            database.initialize_workflow_storage()
            with patch("intake_agent.OpenAI") as provider:
                software = self.submit("Software request")
            provider.assert_not_called()
        self.assertEqual(software["escalation"]["queue"], "Endpoint Support")
        self.assertEqual(software["ticket_status"], "Awaiting review")

    def test_two_step_back_preserves_details_and_impact(self):
        app = AppTest.from_file(str(Path(__file__).with_name("app.py"))).run()
        next(w for w in app.selectbox if w.label == "Affected service").select("New user onboarding").run()
        next(w for w in app.text_input if w.label == "Ticket title").set_value("New starter")
        next(w for w in app.text_input if w.label == "Department").set_value("Operations")
        next(w for w in app.button if w.label == "Continue").click().run()
        self.assertEqual(database.get_tickets(), [])
        next(w for w in app.selectbox if w.label == "Urgency").select("High")
        next(w for w in app.button if w.label == "Back to issue details").click().run()
        self.assertEqual(next(w for w in app.text_input if w.label == "Ticket title").value, "New starter")
        self.assertEqual(next(w for w in app.text_input if w.label == "Department").value, "Operations")
        next(w for w in app.button if w.label == "Continue").click().run()
        self.assertEqual(next(w for w in app.selectbox if w.label == "Urgency").value, "High")
        next(w for w in app.button if w.label == "Submit ticket").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(len(database.get_tickets()), 1)

    def test_ui_request_review_after_suggestions(self):
        intake = IntakeResult(category="vpn_connectivity", reason="Controlled model response", needs_review=False)
        response = KnowledgeResult(
            sufficient_information=True, message="Suggested next step.",
            steps=[TroubleshootingStep(instruction="Record the error.", source_id="KB-VPN-001")],
        )
        with (
            patch.object(workflow, "classify_ticket", return_value=intake),
            patch.object(workflow, "suggest_troubleshooting", return_value=(response, [])),
        ):
            app = AppTest.from_file(str(Path(__file__).with_name("app.py"))).run()
            next(w for w in app.selectbox if w.label == "Affected service").select("VPN").run()
            next(w for w in app.text_input if w.label == "Ticket title").set_value("VPN drops")
            next(w for w in app.text_area if w.label == "Describe the problem").set_value("VPN drops after sign in.")
            next(w for w in app.button if w.label == "Continue").click().run()
            next(w for w in app.button if w.label == "Submit ticket").click().run()
            self.assertFalse(app.exception)
            next(w for w in app.button if w.label == "Still need help? Request IT review").click().run()
            self.assertFalse(app.exception)
        ticket = database.get_tickets()[0]
        self.assertEqual(ticket["status"], "Awaiting review")
        events = database.get_ticket_activity(ticket["ticket_id"])
        self.assertTrue(any(event["event"] == "Ticket queued for review" for event in events))
        self.assertFalse(database.queue_for_review(ticket["ticket_id"]))
        self.assertTrue(database.update_analyst_review(ticket["ticket_id"], "start"))

    def test_interrupted_workflow_stays_available_to_analysts(self):
        with patch("workflow.GRAPH.invoke", side_effect=RuntimeError("Synthetic interruption")):
            app = AppTest.from_file(str(Path(__file__).with_name("app.py"))).run()
            next(w for w in app.text_input if w.label == "Ticket title").set_value("VPN failed")
            next(w for w in app.text_area if w.label == "Describe the problem").set_value("VPN disconnects after login.")
            next(w for w in app.button if w.label == "Continue").click().run()
            next(w for w in app.button if w.label == "Submit ticket").click().run()
        self.assertFalse(app.exception)
        ticket = database.get_tickets()[0]
        self.assertEqual(ticket["status"], "Awaiting review")
        self.assertIsNone(database.get_workflow_result(ticket["ticket_id"]))
        next(w for w in app.button if w.label == "View in ticket queue").click().run()
        next(w for w in app.button if w.label == "Start review").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(database.get_tickets()[0]["status"], "In progress")

    def test_mcp_http_round_trip_and_approval(self):
        report = self.submit("New user onboarding", details={"New hire name": "Taylor Demo"})
        settings = {"owner": "demo", "repo": "smartresolve", "token": "test-only"}
        url = "https://github.com/demo/smartresolve/issues/1"
        messages = []
        client = httpx2.AsyncClient

        def respond(request):
            if request.method != "POST":
                return httpx2.Response(405)
            data = json.loads(request.content)
            messages.append(data)
            method = data["method"]
            if method == "initialize":
                result = {"protocolVersion": data["params"]["protocolVersion"],
                          "capabilities": {"tools": {}}, "serverInfo": {"name": "mock", "version": "1.0"}}
            elif method == "notifications/initialized":
                return httpx2.Response(202)
            elif method == "tools/list":
                result = {"tools": [{"name": "list_issues", "inputSchema": {"type": "object"}}]}
                if data.get("params", {}).get("cursor") == "page-two":
                    result["tools"] = [
                        {"name": name, "inputSchema": {"type": "object"}}
                        for name in ("issue_write", "issue_read")
                    ]
                else:
                    result["nextCursor"] = "page-two"
            elif method == "tools/call":
                params = data["params"]
                self.assertEqual(params["arguments"]["owner"], "demo")
                self.assertEqual(params["arguments"]["repo"], "smartresolve")
                content = {"html_url": url, "title": "Demo issue"} if params["name"] != "list_issues" else {"issues": []}
                result = {"content": [{"type": "text", "text": json.dumps(content)}], "isError": False}
            else:
                self.fail(f"Unexpected MCP message {method}")
            return httpx2.Response(200, json={"jsonrpc": "2.0", "id": data["id"], "result": result})

        with (
            patch.object(github_escalation, "get_github_settings", return_value=settings),
            patch.object(github_mcp, "get_github_settings", return_value=settings),
            patch.object(httpx2, "AsyncClient", side_effect=lambda **kwargs: client(
                transport=httpx2.MockTransport(respond), **kwargs)),
        ):
            draft = github_escalation.build_issue_draft(report)
            self.assertNotIn("Taylor Demo", json.dumps(draft))
            with self.assertRaisesRegex(ValueError, "approve"):
                github_escalation.create_escalation("SR-TEST", draft)
            self.assertEqual(messages, [])
            self.assertEqual(github_escalation.create_escalation("SR-TEST", draft, approved=True), url)
            with self.assertRaisesRegex(ValueError, "already exists"):
                github_escalation.create_escalation("SR-TEST", draft, approved=True)
            self.assertEqual(github_escalation.read_escalated_issue("SR-TEST")["html_url"], url)
            asyncio.run(github_mcp.list_repository_issues())
        tool_calls = [entry["params"]["name"] for entry in messages if entry["method"] == "tools/call"]
        self.assertEqual(tool_calls, ["issue_write", "issue_read", "list_issues"])
        self.assertTrue(any(
            entry["method"] == "tools/list" and entry.get("params", {}).get("cursor") == "page-two"
            for entry in messages
        ))


if __name__ == "__main__":
    unittest.main()
