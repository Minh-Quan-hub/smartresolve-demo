# SmartResolve

SmartResolve is a local, multi-agent IT help desk prototype. It saves support requests, classifies and routes tickets, identifies possible duplicates, and suggests troubleshooting steps with knowledge-base citations. IT analysts can review tickets, record outcomes, and approve eligible escalations to GitHub.

## What the app does

- **Submit a ticket.** The two-step form collects issue details, then impact and urgency. SmartResolve saves the ticket to SQLite before running automated triage.
- **Get troubleshooting guidance.** For routine incidents, SmartResolve retrieves relevant knowledge articles and shows the source for each suggested step. The requester can ask for IT review if they still need help.
- **Review similar tickets.** The prototype distinguishes possible duplicates from related incidents. Analysts review the matches, and each ticket retains its own record.
- **Work the ticket queue.** The queue shows total tickets, tickets awaiting review, and tickets with suggestions ready. Analysts can filter by priority or review status, start a review, save notes, and mark tickets resolved.
- **Handle requests that need human approval.** New-user onboarding generates a provisioning checklist and identifies missing details. Software requests and suspected security issues route directly to their designated review queues.
- **Escalate to GitHub.** An analyst reviews and approves the proposed issue before SmartResolve creates it through the Model Context Protocol (MCP). Suspected-security tickets are excluded from GitHub escalation.

## Supported scenarios

| Scenario | Typical destination |
| --- | --- |
| Account access | Identity and Access |
| VPN, Wi-Fi, application startup, email or calendar | Infrastructure and Applications |
| Printer or scanner, hardware or peripherals | Endpoint Support |
| Software request | Endpoint Support for direct review |
| New-user onboarding | Identity and Access for direct review |
| Suspicious activity | Security for high-priority local review |
| Other or unclear | Service Desk when the issue cannot be classified |

Urgent or organization-wide routine incidents go directly to Service Desk review. Onboarding, software requests, and suspected-security tickets retain their dedicated queues.

## System design

| Component | Role |
| --- | --- |
| Streamlit | Two-step intake form, ticket queue, troubleshooting panels, and analyst controls |
| LangGraph | Coordinates five agents: Intake, Duplicate Detection, Knowledge, Escalation, and Workflow |
| SQLite | Stores tickets, workflow results, analyst activity, and GitHub escalation records |
| ChromaDB | Maintains separate collections for historical ticket matching and knowledge retrieval |
| OpenAI | Provides classification, text embeddings, and cited troubleshooting suggestions |
| GitHub MCP | Creates approved issues and reads linked issue details |

- [System design diagram](SmartResolve_System_Design_Updated.png) ([Mermaid source](SmartResolve_System_Design_Updated.mmd))
- [Ticket workflow diagram](SmartResolve_Workflow_Updated.png) ([Mermaid source](SmartResolve_Workflow_Updated.mmd))
- [Use case definition](SmartResolve_Use_Case_Definition_Updated.docx)

Place these files alongside `README.md` so the links work on GitHub.

## Run locally on a Mac

### 1. Open the project in VS Code

Open the folder containing `app.py`, then select **Terminal → New Terminal**. Use Python 3.12 and run:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
```

### 2. Configure your local environment

Open `.env`, add your OpenAI API key, and save the file.

```dotenv
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4.1-mini

# Optional for GitHub escalation
GITHUB_TOKEN=
GITHUB_OWNER=
GITHUB_REPO=
```

Set `GITHUB_OWNER` and `GITHUB_REPO` for the repository you use for the demo. Keep real credentials in `.env` and commit only `.env.example`. Use fictional tickets for the capstone demo.

### 3. Build the knowledge index and start the app

```bash
python knowledge_agent.py
python -m streamlit run app.py
```

Open [http://127.0.0.1:8501](http://127.0.0.1:8501). Run `python knowledge_agent.py` again after changing `knowledge_base.json`.

To try the app without an OpenAI key, skip the indexing command and submit a **New user onboarding** ticket. That scenario uses the selected service to route directly to Identity and Access.

### 4. Start the app again later

From the same project folder:

```bash
source .venv/bin/activate
python -m streamlit run app.py
```

Press **Control+C** in the terminal to stop the app.

## Demo walkthrough

1. Submit a normal-priority VPN ticket with a location, onset time, error code, and incident ID. Open the troubleshooting steps and check their citations.
2. Submit a second report with the same incident details. Open **Ticket matches** in the queue and look for a possible duplicate. Submit a third report with the same error but a different location, time, and incident ID to see how related incidents are handled.
3. Submit a **New user onboarding** ticket with the required access details left blank. Check the missing-details message, checklist, and Identity and Access queue.
4. Submit a fictional **High** urgency software crash. Open the ticket in the queue, start review, and record an analyst note. If GitHub MCP is configured, review and approve the issue draft.

## Testing and evaluation

```bash
python -m unittest -v test_submission
python evaluate_stage.py 7a
python evaluate_duplicate_upgrade.py
python test_github_mcp.py
```

- `test_submission` runs local application tests with controlled provider responses.
- `evaluate_stage.py 7a` measures category and routing accuracy, workflow completion, and response time. It also exports a guidance review CSV.
- `evaluate_duplicate_upgrade.py` measures duplicate detection precision and recall on labeled synthetic cases.
- `test_github_mcp.py` checks that the configured repository can be read through GitHub MCP. To verify issue creation, approve a fictional escalation in the app and check the resulting GitHub issue link.

The evaluation scripts require an OpenAI key, and the MCP check requires GitHub credentials. The repository also includes a separate read-only VS Code MCP configuration in `.vscode/mcp.json`.

## Prototype scope

SmartResolve runs locally with a shared queue. Queue names represent recommended destinations within the prototype. Authorized IT staff verify identity, provision accounts, install software, and resolve incidents. A shared deployment would need organizational sign-in, requester and analyst permissions, notifications, and data retention controls.
