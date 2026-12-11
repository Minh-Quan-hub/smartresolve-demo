from intake_agent import classify_ticket


sample_ticket = {
    "title": "VPN disconnects after login",
    "description": (
        "My VPN disconnects immediately after I sign in. "
        "I restarted my laptop, but the problem continues."
    ),
    "service": "VPN",
}


if __name__ == "__main__":
    try:
        result = classify_ticket(sample_ticket)

        print("\nIntake agent result")
        print(result.model_dump_json(indent=2))

    except Exception as error:
        print(f"\nClassification failed: {type(error).__name__}")
        print(
            "Check your API key, model access, API balance, "
            "and internet connection."
        )