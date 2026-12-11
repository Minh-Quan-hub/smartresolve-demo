import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import json

DATABASE_PATH = Path(__file__).resolve().parent / "smartresolve.db"


def initialize_database():
    """Create the ticket table if it does not exist."""
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS tickets (
                    ticket_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    service TEXT NOT NULL,
                    impact TEXT NOT NULL,
                    urgency TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)

            connection.execute("""
                CREATE TABLE IF NOT EXISTS classifications (
                    ticket_id TEXT PRIMARY KEY,
                    result_json TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS tickets_by_service_time
                ON tickets (service COLLATE NOCASE, created_at DESC)
            """)


def save_ticket(ticket):
    """Save one ticket using parameterized SQL."""
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute("""
                INSERT INTO tickets (
                    ticket_id,
                    title,
                    description,
                    service,
                    impact,
                    urgency,
                    status,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                ticket["ticket_id"],
                ticket["title"],
                ticket["description"],
                ticket["service"],
                ticket["impact"],
                ticket["urgency"],
                ticket["status"],
                ticket["created_at"],
            ))


def get_tickets():
    """Retrieve tickets from newest to oldest."""
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.row_factory = sqlite3.Row

        rows = connection.execute("""
            SELECT *
            FROM tickets
            ORDER BY created_at DESC
        """).fetchall()

        return [dict(row) for row in rows]



def get_queue_tickets():
    """Include graph priority for tickets whose intake escalated the report."""
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("""
            SELECT tickets.*, json_extract(workflow_results.result_json, '$.escalation.priority') AS workflow_priority
            FROM tickets LEFT JOIN workflow_results USING (ticket_id)
            ORDER BY created_at DESC, ticket_id
        """).fetchall()
        return [dict(row) for row in rows]


def get_duplicate_history(ticket, limit=250):
    """Return a bounded set of earlier tickets for the reported service."""
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("""
            SELECT tickets.ticket_id, title, description, created_at
            FROM tickets LEFT JOIN classifications USING (ticket_id)
            WHERE service = ? COLLATE NOCASE AND created_at <= ? AND tickets.ticket_id != ?
              AND COALESCE(json_extract(classifications.result_json, '$.category'), '') != 'suspected_security'
            ORDER BY created_at DESC, tickets.ticket_id
            LIMIT ?
        """, (ticket["service"], ticket["created_at"], ticket["ticket_id"], limit)).fetchall()
        return [dict(row) for row in rows]


def save_classification(ticket_id, result):
    """Save an agent result without changing existing tickets."""
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute("""
                INSERT INTO classifications (
                    ticket_id,
                    result_json
                )
                VALUES (?, ?)
                ON CONFLICT(ticket_id)
                DO UPDATE SET result_json = excluded.result_json
            """, (
                ticket_id,
                json.dumps(result),
            ))

def initialize_workflow_storage():
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS workflow_results (
                    ticket_id TEXT PRIMARY KEY,
                    result_json TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS ticket_activity (
                    id INTEGER PRIMARY KEY,
                    ticket_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    note TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS ticket_activity_by_ticket
                ON ticket_activity (ticket_id, id)
            """)


def record_ticket_activity(connection, ticket_id, event, note=""):
    connection.execute("""
        INSERT INTO ticket_activity (ticket_id, event, note, created_at)
        VALUES (?, ?, ?, ?)
    """, (ticket_id, event, note, datetime.now(timezone.utc).isoformat(timespec="seconds")))


def queue_for_review(ticket_id, reason="Requester asked for IT review."):
    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
        cursor = connection.execute("""
            UPDATE tickets SET status = 'Awaiting review'
            WHERE ticket_id = ? AND status IN ('New', 'Suggestions ready')
        """, (ticket_id,))
        if cursor.rowcount != 1:
            return False
        record_ticket_activity(connection, ticket_id, "Ticket queued for review", reason)
        return True


def update_analyst_review(ticket_id, action, note=""):
    """Apply a valid analyst action and record it in the same transaction."""
    actions = {
        "start": (("Awaiting review", "New", "Suggestions ready"), "In progress", "Analyst started review"),
        "note": (("In progress",), "In progress", "Analyst added a note"),
        "resolve": (("In progress",), "Resolved", "Analyst resolved the ticket"),
    }
    expected, updated, event = actions[action]
    note = note.strip()
    if action in {"note", "resolve"} and not note:
        raise ValueError("Enter a note before saving or resolving.")

    with closing(sqlite3.connect(DATABASE_PATH)) as connection, connection:
        placeholders = ", ".join("?" for _ in expected)
        cursor = connection.execute(f"""
            UPDATE tickets SET status = ?
            WHERE ticket_id = ? AND status IN ({placeholders})
        """, (updated, ticket_id, *expected))
        if cursor.rowcount != 1:
            return False
        record_ticket_activity(connection, ticket_id, event, note)
        return True


def get_ticket_activity(ticket_id):
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute("""
            SELECT event, note, created_at
            FROM ticket_activity
            WHERE ticket_id = ?
            ORDER BY id
        """, (ticket_id,)).fetchall()
        return [dict(row) for row in rows]


def save_workflow_result(ticket_id, result):
    """Save the report and ticket status in one transaction."""
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute("""
                INSERT INTO workflow_results (
                    ticket_id,
                    result_json
                )
                VALUES (?, ?)
                ON CONFLICT(ticket_id)
                DO UPDATE SET result_json = excluded.result_json
            """, (
                ticket_id,
                json.dumps(result),
            ))

            connection.execute("""
                UPDATE tickets
                SET status = ?
                WHERE ticket_id = ? AND status = 'New'
            """, (
                result["status"],
                ticket_id,
            ))
            record_ticket_activity(connection, ticket_id, "Agent processed the ticket", result["status"])


def get_workflow_result(ticket_id):
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        row = connection.execute("""
            SELECT workflow_results.result_json, tickets.status
            FROM workflow_results
            LEFT JOIN tickets USING (ticket_id)
            WHERE workflow_results.ticket_id = ?
        """, (ticket_id,)).fetchone()

        if row is None:
            return None
        report = json.loads(row[0])
        report["ticket_status"] = row[1] if row[1] is not None else report["status"]
        return report
