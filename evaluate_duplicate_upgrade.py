"""Run the updated duplicate agent on the original and fresh synthetic cases."""

import json
import os
from datetime import datetime, timezone

import evaluate_stage as benchmark
from dotenv import load_dotenv

FRESH_HISTORY = [
    ("F-01", "Summit tunnel drops", "The Summit VPN disconnected with code X31 at 08:45 Friday in Building J.", "VPN"),
    ("F-02", "Sketchpad closes during launch", "Sketchpad 2.7 fails at startup on Windows in Room 204 and reports code D39.", "Software"),
    ("F-03", "Portal lockout during orientation", "Account: training27. The training account was locked at 13:20 Wednesday after multiple login attempts.", "Account access"),
    ("F-04", "Remote desktop tunnel outage", "Incident IT-782. The VPN tunnel dropped across the training network.", "VPN"),
]
FRESH_CASES = [
    ("Friday loss of remote access", "At 8:45 AM Friday in Building J, the Summit VPN tunnel cut off and displayed X31.", "VPN", {"F-01"}, "new paraphrase"),
    ("Design tool never opens", "The Windows workstation in Room 204 closes Sketchpad v2.7 at the splash screen. Error D39 appears.", "Software", {"F-02"}, "new paraphrase"),
    ("Training login refuses access", "Account: training27. It stopped accepting sign-ins at 1:20 PM Wednesday after several incorrect attempts.", "Account access", {"F-03"}, "new paraphrase"),
    ("Training group lost connection", "There is an existing incident #IT-782 about this dropped VPN connection.", "VPN", {"F-04"}, "shared incident reference"),
    ("Summit tunnel drops", "The Summit VPN disconnected with X31 at 08:45 Friday in Building K.", "VPN", set(), "different location"),
    ("Sketchpad closes during launch", "Sketchpad 2.8 fails at startup on Windows in Room 204 and reports D39.", "Software", set(), "different version"),
    ("Portal lockout during orientation", "Account: training28. The training account was locked at 13:20 Wednesday after multiple login attempts.", "Account access", set(), "different account"),
    ("Friday loss of remote access", "At 11:05 Friday in Building J, the Summit VPN tunnel cut off and displayed X31.", "VPN", set(), "different onset"),
    ("Tunnel disconnect", "VPN keeps disconnecting with code X31. I do not know where or when this began.", "VPN", set(), "insufficient incident context"),
    ("Projector has no signal", "The projector shows a blank screen when connected over HDMI.", "Other", set(), "unrelated"),
    ("Request for a VPN installer", "Where can a new staff member get the approved installer?", "VPN", set(), "unrelated"),
    ("A different incident at another site", "Incident IT-783. The VPN tunnel dropped across another site.", "VPN", set(), "different incident reference"),
]


def run_comparison(database, knowledge_agent, duplicate_agent):
    results = {"original_regression_check": benchmark.run_7b(database, knowledge_agent, duplicate_agent)}
    history, cases = benchmark.HISTORY, benchmark.DUPLICATE_CASES
    try:
        benchmark.HISTORY, benchmark.DUPLICATE_CASES = FRESH_HISTORY, FRESH_CASES
        results["fresh_retest"] = benchmark.run_7b(database, knowledge_agent, duplicate_agent)
    finally:
        benchmark.HISTORY, benchmark.DUPLICATE_CASES = history, cases
    for report in results.values():
        report["summary"].pop("similarity_threshold", None)
        report["summary"]["related_similarity_threshold"] = duplicate_agent.SIMILARITY_THRESHOLD
    return results


def main():
    load_dotenv(benchmark.ROOT / ".env", override=True)
    if not os.getenv("OPENAI_API_KEY", "").strip():
        raise SystemExit("Add your OpenAI key to the project's .env file.")
    import database
    import duplicate_agent
    import knowledge_agent

    results = run_comparison(database, knowledge_agent, duplicate_agent)
    results["embedding_model"] = knowledge_agent.EMBEDDING_MODEL
    output = benchmark.ROOT / "evaluation_stage"
    output.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = output / f"duplicate_upgrade_{stamp}.json"
    path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    for name in ("original_regression_check", "fresh_retest"):
        print(f"\n{name}:\n{json.dumps(results[name]['summary'], indent=2)}")
    print(f"\nSaved: {path}")


if __name__ == "__main__":
    main()
