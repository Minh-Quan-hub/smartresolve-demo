import asyncio
import json
import re
import sqlite3
from contextlib import closing

import httpx2
from mcp import ClientSession, types
from mcp.client.streamable_http import streamable_http_client

from database import DATABASE_PATH, get_workflow_result
from github_mcp import MCP_URL, get_github_settings, require_issue_tool


def initialize_escalation_storage():
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS github_escalations (
                    ticket_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    draft_json TEXT NOT NULL,
                    issue_url TEXT
                )
            """)


def get_escalation(ticket_id):
    initialize_escalation_storage()

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.row_factory = sqlite3.Row

        row = connection.execute("""
            SELECT *
            FROM github_escalations
            WHERE ticket_id = ?
        """, (ticket_id,)).fetchone()

        return dict(row) if row else None


def build_issue_draft(report):
    settings = get_github_settings()
    ticket = report["ticket"]
    classification = report["classification"]
    escalation = report["escalation"]

    reasons = "\n".join(
        f"- {reason}"
        for reason in escalation["reasons"]
    )

    steps = "\n".join(
        f"- {step['instruction']} "
        f"(source: {step['source_id']})"
        for step in report.get("guidance", {}).get("steps", [])
    ) or "No troubleshooting suggestions were generated."

    description = ticket["description"]
    guidance_heading = "Suggested troubleshooting"
    guidance_note = (
        "These are AI-assisted recommendations. "
        "Suggested steps are not confirmed attempts or fixes."
    )
    onboarding = report.get("onboarding")
    if onboarding:
        description = "Review the onboarding request in SmartResolve."
        guidance_heading = "IT provisioning checklist"
        guidance_note = "IT records completion after verifying the approved access."
        steps = "\n".join(f"- {step}" for step in onboarding["checklist"])
        to_confirm = onboarding["details_to_confirm"]
        if to_confirm:
            steps += f"\n\nDetails to confirm: {', '.join(to_confirm)}."

    body = (
        "## SmartResolve support escalation\n\n"
        f"Reference: [SmartResolve {ticket['ticket_id']}]\n\n"
        "## Reported problem\n\n"
        f"{description}\n\n"
        "## Triage\n\n"
        f"- Reported service: {ticket['service']}\n"
        f"- Impact: {ticket['impact']}\n"
        f"- Priority: {escalation['priority']}\n"
        f"- AI category: {classification['category']}\n"
        f"- Recommended support queue: {escalation['queue']}\n\n"
        "## Review reasons\n\n"
        f"{reasons}\n\n"
        f"## {guidance_heading}\n\n"
        f"{steps}\n\n"
        f"{guidance_note}"
    )

    return {
        "owner": settings["owner"],
        "repo": settings["repo"],
        "title": (f"[{ticket['ticket_id']}] New user onboarding" if onboarding
                  else f"[{ticket['ticket_id']}] {ticket['title']}"),
        "body": body,
    }


async def call_issue_tool(tool_name, arguments):
    if tool_name not in {"issue_write", "issue_read"}:
        raise ValueError("Unsupported MCP tool.")

    settings = get_github_settings()

    # Always use the repository configured in .env.
    if (
        arguments["owner"] != settings["owner"]
        or arguments["repo"] != settings["repo"]
    ):
        raise ValueError("The repository configuration changed.")

    if (
        tool_name == "issue_write"
        and arguments.get("method") != "create"
    ):
        raise ValueError("Only issue creation is supported.")

    if (
        tool_name == "issue_read"
        and arguments.get("method") != "get"
    ):
        raise ValueError("Only reading issue details is supported.")

    headers = {
        "Authorization": f"Bearer {settings['token']}",
        "X-MCP-Toolsets": "issues",
    }

    if tool_name == "issue_read":
        headers["X-MCP-Readonly"] = "true"

    async with asyncio.timeout(60):
        async with httpx2.AsyncClient(
            headers=headers,
            timeout=httpx2.Timeout(40.0, connect=15.0),
            follow_redirects=False,
        ) as http_client:

            async with streamable_http_client(
                MCP_URL,
                http_client=http_client,
            ) as (read_stream, write_stream):

                async with ClientSession(
                    read_stream,
                    write_stream,
                ) as session:

                    await session.initialize()
                    await require_issue_tool(session, tool_name)

                    result = await session.call_tool(
                        tool_name,
                        arguments=arguments,
                    )

                    if not isinstance(result, types.CallToolResult) or result.is_error:
                        raise RuntimeError(
                            "GitHub reported an MCP tool error."
                        )

                    if result.structured_content is not None:
                        return result.structured_content

                    payloads = []

                    for block in result.content:
                        if block.type == "text":
                            try:
                                payloads.append(
                                    json.loads(block.text)
                                )
                            except json.JSONDecodeError:
                                continue

                    if not payloads:
                        raise RuntimeError(
                            "GitHub returned an unreadable response."
                        )

                    return (
                        payloads[0]
                        if len(payloads) == 1
                        else payloads
                    )


def normalize_issue_url(value, draft):
    if not isinstance(value, str):
        return None

    repository = (
        f"{re.escape(draft['owner'])}/"
        f"{re.escape(draft['repo'])}"
    )

    match = re.fullmatch(
        rf"https://github\.com/{repository}/issues/([1-9]\d*)",
        value,
        flags=re.IGNORECASE,
    )

    if not match:
        match = re.fullmatch(
            rf"https://api\.github\.com/repos/"
            rf"{repository}/issues/([1-9]\d*)",
            value,
            flags=re.IGNORECASE,
        )

    if not match:
        return None

    return (
        f"https://github.com/{draft['owner']}/"
        f"{draft['repo']}/issues/{match.group(1)}"
    )


def find_issue_url(payload, draft):
    if isinstance(payload, dict):
        for key in ("html_url", "url"):
            url = normalize_issue_url(
                payload.get(key),
                draft,
            )
            if url:
                return url

        for value in payload.values():
            if isinstance(value, (dict, list)):
                url = find_issue_url(value, draft)
                if url:
                    return url

    elif isinstance(payload, list):
        for item in payload:
            url = find_issue_url(item, draft)
            if url:
                return url

    return None


def create_escalation(ticket_id, approved_draft, approved=False):
    if not approved:
        raise ValueError("Review and approve the draft first.")

    report = get_workflow_result(ticket_id)

    if not report:
        raise ValueError("No saved workflow report exists.")

    if (
        report["classification"]["category"] == "suspected_security"
        or report["ticket_status"] not in {"Awaiting review", "In progress"}
    ):
        raise ValueError("This ticket is not eligible for escalation.")

    current_draft = build_issue_draft(report)

    if current_draft != approved_draft:
        raise ValueError(
            "The draft changed. Refresh and review it again."
        )

    initialize_escalation_storage()

    # Reserve this ticket before contacting GitHub.
    # The primary key blocks another creation attempt.
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            cursor = connection.execute("""
                INSERT OR IGNORE INTO github_escalations (
                    ticket_id,
                    status,
                    draft_json,
                    issue_url
                )
                SELECT ?, ?, ?, NULL
                FROM tickets
                WHERE ticket_id = ? AND status IN ('Awaiting review', 'In progress')
            """, (
                ticket_id,
                "pending",
                json.dumps(current_draft),
                ticket_id,
            ))

            if cursor.rowcount != 1:
                raise ValueError(
                    "The ticket is resolved or an escalation attempt already exists."
                )

    try:
        payload = asyncio.run(
            call_issue_tool(
                "issue_write",
                {
                    **current_draft,
                    "method": "create",
                },
            )
        )

        issue_url = find_issue_url(payload, current_draft)

        if not issue_url:
            raise RuntimeError(
                "GitHub did not return a verified issue URL."
            )

        with closing(sqlite3.connect(DATABASE_PATH)) as connection:
            with connection:
                connection.execute("""
                    UPDATE github_escalations
                    SET status = 'created', issue_url = ?
                    WHERE ticket_id = ?
                """, (issue_url, ticket_id))

        return issue_url

    except Exception:
        with closing(sqlite3.connect(DATABASE_PATH)) as connection:
            with connection:
                connection.execute("""
                    UPDATE github_escalations
                    SET status = 'uncertain'
                    WHERE ticket_id = ?
                """, (ticket_id,))

        raise


def read_escalated_issue(ticket_id):
    record = get_escalation(ticket_id)

    if not record or record["status"] != "created":
        raise ValueError("No confirmed issue link is available.")

    draft = json.loads(record["draft_json"])
    url = normalize_issue_url(record["issue_url"], draft)

    if not url:
        raise ValueError("The saved issue URL is invalid.")

    issue_number = int(url.rsplit("/", 1)[1])

    return asyncio.run(
        call_issue_tool(
            "issue_read",
            {
                "method": "get",
                "owner": draft["owner"],
                "repo": draft["repo"],
                "issue_number": issue_number,
            },
        )
    )
