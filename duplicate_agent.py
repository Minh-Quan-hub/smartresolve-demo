"""Find related reports, then look for evidence of the same incident."""

import re
from math import isfinite

import chromadb

from database import get_duplicate_history
from knowledge_agent import ROOT, embed_texts, get_openai_client

COLLECTION_NAME = "tickets_openai_small_cosine_v1"
# This threshold controls "related" suggestions only. It does not establish a duplicate.
SIMILARITY_THRESHOLD = 0.55
CANDIDATE_LIMIT = 8
DISPLAY_LIMIT = 3

WEEKDAY = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday"
PATTERNS = {
    "location": (
        r"\b(?:lab|building|site|room)\s+(?:[a-z]|[a-z]*\d[\w-]{0,10})\b",
        r"\b(?:north|south|east|west|central|downtown|[a-z][a-z0-9-]{1,24}) office\b",
        r"\b[a-z][a-z0-9-]{1,24} lab(?=\s+(?:macs?|windows|linux|workstations?|computers?|devices?))\b",
    ),
    "account": (r"\b(?:account(?: id)?|username)\s*[:=]\s*([a-z0-9_.-]+)",),
    "device": (r"\b(?:device(?: id)?|asset(?: id)?)\s*[:=]\s*([a-z0-9-]+)",),
    "version": (r"\b(?:v(?:ersion)?\s*|build\s+)?(\d{1,4}(?:\.\d{1,4}){1,3})(?![.\d])",),
    "platform": (r"\b(?:macos|macs?|windows|linux|ios|android)\b",),
    "error code": (
        r"\b(?:[a-z]{1,5}[-_]\d{2,6}|[a-z]{1,3}\d{2,6}|0x[0-9a-f]+)\b",
    ),
    "day": (rf"\b(?:{WEEKDAY})\b",),
    "date": (r"\b\d{4}-\d{2}-\d{2}\b",),
    "time of day": (r"\b(?:morning|afternoon|evening)\b",),
    "incident reference": (r"\b(?:incident|outage)(?: id)?\s*(?:[:#=]\s*)?([a-z]+-\d+)\b",),
}
CLOCK = re.compile(r"(?<![\w:])(\d{1,2}):(\d{2})(?:\s*(am|pm)\b)?(?![\w:])")
LOCATION_FILLERS = {"the office", "our office", "your office", "the lab", "our lab", "your lab"}
DISTINCT = re.compile(
    r"\b(?:separate incident|different incident|different account|different device|"
    r"new occurrence|new incident|earlier .{0,55}? (?:was |has been )?resolved)\b"
)


def ticket_text(ticket):
    return f"{ticket['title']}\n{ticket['description']}"


def context(ticket):
    text = ticket_text(ticket).casefold().replace("’", "'")
    fields = {
        name: {value for pattern in patterns for value in re.findall(pattern, text)}
        for name, patterns in PATTERNS.items()
    }
    # Normalize formatting variants so a colon or leading zero does not change a match.
    fields["location"] -= LOCATION_FILLERS
    fields["platform"] = {"mac" if v in {"mac", "macs", "macos"} else v
                          for v in fields["platform"]}
    fields["error code"] = {re.sub(r"[-_]", "", v) for v in fields["error code"]}
    fields["clock"] = set()
    for hours, minutes, suffix in CLOCK.findall(text):
        h, m = int(hours), int(minutes)
        if m >= 60 or h >= 24 or (suffix and not 1 <= h <= 12):
            continue
        if suffix:
            h = h % 12 + (12 if suffix == "pm" else 0)
        fields["clock"].add(f"{h:02d}:{m:02d}")
    # Codes captured as explicitly labeled references or locations serve those roles only.
    identifiers = fields["incident reference"] | fields["account"] | fields["device"]
    fields["error code"] -= {re.sub(r"[-_]", "", v) for v in identifiers}
    return fields, bool(DISTINCT.search(ticket["description"].casefold()))


def compare_context(left, right, score):
    """Return a review label and an explanation of the context evidence."""
    a, distinct_a = left
    b, distinct_b = right
    conflicts = [key for key in a if a[key] and b[key] and a[key].isdisjoint(b[key])]
    same = {key for key in a if len(a[key]) == 1 and a[key] == b[key]}
    ambiguous = [key for key in a if a[key] and b[key] and a[key] != b[key]
                 and key not in conflicts]
    shared_reference = "incident reference" in same
    shared_scope = bool(same & {"location", "account", "device"})
    precise_onset = {"clock", "day"} <= same or {"clock", "date"} <= same
    coarse_onset = {"day", "time of day"} <= same or "date" in same
    supporting = "error code" in same or "version" in same
    same_release = {"error code", "version", "platform"} <= same
    contextual_match = shared_reference or (
        shared_scope and (precise_onset or (coarse_onset and supporting) or same_release)
    )

    if contextual_match and not (conflicts or ambiguous or distinct_a or distinct_b):
        fields = ", ".join(sorted(same))
        return "possible_duplicate", f"Matching incident details: {fields}. Reviewer confirmation is needed."

    # Shared codes and references can surface useful related incidents at lower scores.
    if score >= SIMILARITY_THRESHOLD or supporting or shared_reference:
        if conflicts:
            reason = "Different " + ", ".join(conflicts) + "."
        elif distinct_a or distinct_b:
            reason = "A report explicitly describes a separate incident."
        elif ambiguous:
            reason = "Some details are ambiguous: " + ", ".join(ambiguous) + "."
        else:
            reason = "Similar issue, with too little matching incident detail to suggest a duplicate."
        return "related", reason
    return None, ""


def get_ticket_collection():
    client = chromadb.PersistentClient(path=str(ROOT / "chroma_data"))
    return client.get_or_create_collection(
        name=COLLECTION_NAME,
        embedding_function=None,
        configuration={"hnsw": {"space": "cosine"}},
    )


def index_previous_tickets(client, collection, previous_tickets):
    """Index eligible history once. Old vectors remain compatible."""
    if not previous_tickets:
        return
    ids = [ticket["ticket_id"] for ticket in previous_tickets]
    existing = set()
    for start in range(0, len(ids), 50):
        existing.update(collection.get(ids=ids[start:start + 50], include=[])["ids"])
    missing = [ticket for ticket in previous_tickets if ticket["ticket_id"] not in existing]
    for start in range(0, len(missing), 50):
        batch = missing[start:start + 50]
        texts = [ticket_text(ticket) for ticket in batch]
        collection.upsert(
            ids=[ticket["ticket_id"] for ticket in batch],
            documents=texts,
            embeddings=embed_texts(client, texts),
        )


def find_ticket_matches(ticket):
    """Return distinct possible duplicate and related lists for the saved report."""
    result = {"duplicates": [], "related_tickets": []}
    eligible = {row["ticket_id"]: row for row in get_duplicate_history(ticket)}
    if not eligible:
        return result
    client = get_openai_client()
    collection = get_ticket_collection()
    index_previous_tickets(client, collection, list(eligible.values()))
    matches = collection.query(
        query_embeddings=embed_texts(client, [ticket_text(ticket)]),
        ids=list(eligible),
        n_results=min(CANDIDATE_LIMIT, len(eligible)),
        include=["distances"],
    )
    query_context = context(ticket)
    for ticket_id, distance in zip(matches["ids"][0], matches["distances"][0]):
        row = eligible[ticket_id]
        score = 1.0 - float(distance)
        if not isfinite(score):
            continue
        score = min(1.0, max(-1.0, score))
        label, reason = compare_context(query_context, context(row), score)
        if label is None:
            continue
        item = {
            "ticket_id": ticket_id, "title": row["title"], "description": row["description"],
            "created_at": row["created_at"], "similarity": round(score, 3), "reason": reason,
        }
        key = "duplicates" if label == "possible_duplicate" else "related_tickets"
        if len(result[key]) < DISPLAY_LIMIT:
            result[key].append(item)
    return result


def find_possible_duplicates(ticket):
    """Preserve compatibility with Stage 4 and the Stage 7 evaluator."""
    return find_ticket_matches(ticket)["duplicates"]
