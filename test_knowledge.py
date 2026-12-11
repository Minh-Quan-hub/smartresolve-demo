from intake_agent import classify_ticket
from knowledge_agent import suggest_troubleshooting


ticket = {
    "title": "VPN disconnects after login",
    "description": (
        "My VPN disconnects immediately after I connect. "
        "I restarted my laptop, but the problem continues."
    ),
    "service": "VPN",
}


if __name__ == "__main__":
    try:
        classification = classify_ticket(ticket)

        guidance, sources = suggest_troubleshooting(
            ticket,
            classification,
        )

        print("\nClassification:")
        print(classification.category)

        print("\nRetrieved sources:")
        for source in sources:
            print(f"{source['id']}: {source['title']}")

        print("\nKnowledge agent result:")
        print(guidance.model_dump_json(indent=2))

    except Exception as error:
        print(f"\nTest failed: {type(error).__name__}")