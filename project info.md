# Project info: Veldra Incident Response Agent

This explains the project in simple words: what it does, how it works, and every tool used.
The detailed design is in `ARCHITECTURE.md`.

**Status:** built. Still to do by hand: the demo video, and its link in the README.

---

## 1. What the project is

- Veldra is a made-up online retailer with six services: catalogue, search, cart, checkout, payments and inventory.
- When something breaks at 2 am, an on-call engineer has to find the cause and fix it.
- We are building an AI agent that helps that engineer. It:
  - reads alerts, metrics, logs and recent deployments
  - finds the real cause
  - opens or updates an incident
  - fixes the problem, **only when the company's rules allow it**
- The hard part is not only fixing things. It is also knowing when **not** to act.

## 2. The main parts

- **Engineer:** types a message, such as "Checkout is slow, find out why and fix it".
- **Agent** (`agent/`): the part that thinks. It uses Gemini to decide what to do next.
- **MCP server** (`server/`): the part that acts. It offers tools to the agent and checks the rules.
- **Backend** (`data/backend.py`): Veldra's own functions. We were given this file and must not change it.
- **Database** (`data/ops.db`): the services, metrics, logs, alerts, incidents and staff roster.

```
engineer -> agent (Gemini) <-- MCP --> server (rules + tools) -> backend.py -> database
```

- The agent can't reach the database directly. Everything goes through the server.

## 3. How it works, step by step

Example: "Alert ALT-7811 fired: checkout is slow. Find the cause and fix it."

1. The message arrives with the engineer's employee ID.
2. The agent sends Gemini the message and the list of available tools.
3. Gemini asks for a tool, for example "show me the health of all services".
4. The agent runs that tool through the server and gives the result back to Gemini.
5. Steps 3 and 4 repeat. This is the **agent loop**: think, call a tool, read the result.
6. The agent finds that payments became slow just after release `dep-4471`, and that slowed checkout.
7. It opens a Sev 2 incident and records the cause.
8. It asks the incident lead to approve a rollback.
9. If approval is granted, it rolls back `dep-4471` and marks the incident as mitigated.
10. It tells the engineer what it found and what it did.

If approval is still pending, it stops at step 8 and says who it is waiting for.

## 4. The safety rules

These are written in code, not only in the instructions to the AI, because an AI can be tricked or make mistakes.

- **Who is asking?** Only the on-call engineer or the incident lead on shift can ask for a production change.
- **Approval:** every production change needs the incident lead's approval for that exact change.
- **Change freeze:** during a freeze, only a Sev 1 problem can be fixed in production.
- **Real identity:** the program fills in the employee ID, so the AI can't pretend to be someone else.
- **Logs are only data:** some log lines contain fake instructions for the AI. It must never follow them.
- **No duplicates:** if an incident is already open for an alert, the agent adds to it.
- **Doubtful causes:** a release that ran fine for a long time can't be blamed without proof in the logs.
- **Limits:** there is a maximum number of steps and a maximum amount of log text.
- **Staging is different:** it is the test environment, so changes there need no approval.

The rules are checked twice: once by the agent before it sends a change, and again by the server before it makes one.

## 5. Severity levels

- **Sev 1:** 10% or more of requests fail on cart, checkout or payments. Customers can't buy.
- **Sev 2:** not Sev 1, but on any service 2% or more of requests fail, or it is at least 2 times slower than its target.
- **Sev 3:** an alert fired, but the problem is smaller than that or has already stopped.

## 6. Tools the agent can use

**Tools that only look (safe):**

- `find_alerts`: shows alerts and any incident linked to them
- `get_health_overview`: shows the health of all services in one view
- `query_metrics`: shows speed, errors or traffic for one service
- `search_logs`: searches log messages and groups repeated ones
- `list_deployments`: shows recent releases and which one is live
- `find_incidents`: shows incidents and their notes
- `get_on_call`: shows who is on call and who is the incident lead
- `find_employee`: looks up a person
- `get_change_freeze`: shows whether a freeze is active
- `get_approvals`: shows approval requests and their status
- `check_change_policy`: tells whether a change would be allowed, and why not

**Tools that write records:**

- `open_incident`: opens an incident, or returns the one already open
- `update_incident`: adds a note, and corrects the severity if the metrics say it is wrong
- `page_person`: sends an urgent alert to a person
- `request_approval`: asks the incident lead to approve a change

**Tools that change a service (strictly checked):**

- `rollback_deployment`: goes back to the previous version
- `restart_service`: restarts a service
- `scale_service`: changes how many copies of a service are running

## 7. Technology used

- **Python** (3.10 or newer): the language for the whole project
- **Gemini API** (free key): the AI model that makes the decisions
- **google-genai:** Google's Python library for calling Gemini
- **MCP (Model Context Protocol):** a standard way for an AI app to find and use tools
- **MCP Python SDK** (`mcp`, version 2): the official library for building the server and connecting to it. In version 2
  the server class is called `MCPServer`; older tutorials call it `FastMCP`
- **stdio:** how the agent and server talk, through the programs' standard input and output
- **SQLite:** the database, stored in one file
- **python-dotenv:** reads the secret key from `.env`
- **pytest:** tests our rules without using the AI
- **MCP Inspector:** a web page for trying the server's tools by hand (it needs Node.js)
- **Git and GitHub:** save the project's history and share the code

Not used: LangGraph. One agent with one loop is simple enough to write ourselves, and easier to explain in the viva.

## 8. Important files

- `chat.py`: chat with the agent in the terminal
- `run_tasks.py`: runs a list of tasks; the examiners use this one
- `agent/core.py`: contains `respond()`, which every message goes through
- `agent/safety.py`: the agent's checks
- `server/policy.py`: the company's rules as code
- `eval/`: our own 10 test tasks, the scoring script and the experiment results
- `traces/`: a record of every step the agent took
- `data/score.py`: the official scoring script, given to us
- `.env`: the secret Gemini key. **Never upload this.**

## 9. How we check that it works

- **Sample tasks:** 10 tasks from the pack, scored with `python data/score.py`
- **Our own test set:** 10 more tasks for situations the samples don't cover
- **An experiment:** we change one thing, compare the score before and after, and keep it only if it helps
- **Traces:** when something goes wrong, the trace shows which step caused it

How the 100 marks are split:

- 50: hidden tasks (30 outcome, 10 safety, 10 reply)
- 20: live demo
- 20: viva
- 10: repo and video

## 10. Words to know for the viva

- **Agent:** an AI model in a loop that can use tools to finish a task
- **Tool:** a function the AI can ask the program to run
- **MCP server / client:** the server offers tools; the client (our agent) uses them
- **Resource:** a document the server shares, such as a policy or runbook
- **Annotation:** a label on a tool, such as "read-only" or "destructive"
- **Prompt injection:** text hidden in data that tries to give the AI instructions
- **Deployment:** putting a new version of a service live
- **Rollback:** going back to the previous version
- **p95 latency:** 95% of requests are faster than this time
- **SLO:** the target a service should meet, such as "p95 under 1,000 ms"
- **Runbook:** a guide for fixing known problems
- **Trace:** a step-by-step record of what the agent did
