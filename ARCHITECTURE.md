# Architecture: Veldra Incident Response Agent

Status: built. This file describes the finished project.

Sources: the capstone brief (PDF), the pack README, `backend.py`, `score.py`, the four policy and runbook files, the
10 sample tasks, and the Module 3 and 4 material.

---

## 1. The system in one picture

```
 engineer (employee ID + message)
        |
        v
 chat.py / run_tasks.py
        |   respond(session_id, user, message) -> reply text
        v
+--------------------------- agent/ (MCP client) ----------------------------+
|  core.py      session history + the loop: think -> call tool -> read       |
|  llm.py       Gemini calls, retries, backoff                               |
|  safety.py    GATE 1: adds the real user ID, holds changes, limits         |
|  trace.py     writes traces/<session>.jsonl                                |
|  mcp_client.py  starts the server, reads tools / resources / prompt        |
+-----------------------------------|----------------------------------------+
                                    |  MCP over stdio (JSON-RPC)
+-----------------------------------v----------------------------------------+
|  server/ (MCP server, official Python SDK)                                 |
|  tools_read.py      metrics, logs, deployments, alerts, roster, freeze     |
|  tools_change.py    incidents, paging, approvals, rollback/restart/scale   |
|  policy.py          GATE 2: roster + freeze + severity + exact approval    |
|  resources.py       4 policy/runbook documents, 1 prompt                   |
+-----------------------------------|----------------------------------------+
                                    |  Python import (only the server does this)
                                    v
                     data/backend.py -> data/work/ops.db
                                     -> data/work/audit.jsonl
```

The agent never imports `backend.py`. The server never calls a model.

## 2. Folder layout

`C2/` is the root of the Git repo. On GitHub it is named `genai-nexus-capstone2-yourfirstname`.

```
C2/
  README.md              install, run, scores, demo video link
  ARCHITECTURE.md        this file
  requirements.txt       every library with its exact version
  .env.example           GEMINI_API_KEY=
  .env                   your real key                            NOT committed
  .gitignore             .env  .venv/  data/  traces/  reference/
  chat.py                python chat.py --user E1071
  run_tasks.py           python run_tasks.py <tasks> <results>
  server/
    __init__.py
    __main__.py          python -m server
    app.py               creates the MCP server and registers everything
    common.py            turns policy and backend errors into tool errors
    tools_read.py        read-only tools
    tools_change.py      tools that change something
    policy.py            the rules, as plain Python functions
    views.py             shortens metrics and logs for the model
    resources.py         documents and the incident-summary prompt
  agent/
    __init__.py
    core.py              respond(session_id, user, message)
    llm.py               Gemini wrapper
    mcp_client.py        stdio connection to the server
    safety.py            agent-side checks and limits
    prompts.py           system prompt
    trace.py             trace writer
    config.py            model name and limits, all in one place
  eval/
    test_set.json        your own 10 tasks
    evaluate.py          runs and scores them
    experiments.md       before-and-after results
    sample_traces/       2 traces, copied from traces/
  tests/
    test_policy.py       tests for the rules, no model needed
    test_server.py       tests for the tools, no model needed
    test_agent.py        tests for the loop and gate 1, with a scripted model
    conftest.py          gives every test its own database copy
  data/                  the unzipped pack                        NOT committed
  traces/                written on every run                     NOT committed
  reference/             course material for us to read            NOT committed
```

`tests/` and `ARCHITECTURE.md` are additions. Everything else is required by the brief or sits inside a required folder.

## 3. MCP server

### 3.1 Read-only tools (`readOnlyHint=true`)

| Tool | Wraps | Why it is shaped this way |
|---|---|---|
| `find_alerts` | `get_alert`, `list_alerts` | Also returns linked incidents, so duplicates are visible at once |
| `get_health_overview` | `query_metrics` for all six services | One call shows p95, errors and traffic against the SLO and 24 h earlier, when each problem started, and the severity by policy |
| `query_metrics` | `query_metrics` | Detail for one service, in longer steps so it stays short |
| `search_logs` | `search_logs` | Groups repeated lines with a count and an example, caps the length, marks the text as untrusted |
| `list_deployments` | `list_deployments`, `get_deployment` | Shows which deployment is live and when it finished |
| `find_incidents` | `list_incidents`, `get_incident` | Active incidents, or one with its notes |
| `get_on_call` | `get_on_call`, `get_employee` | Names both people on shift, and says whether the requester is one |
| `find_employee` | `find_employee` | Finds the service owner to page |
| `get_change_freeze` | `get_change_freeze` | Active or not, and when it ends |
| `get_approvals` | `get_approval`, `list_approvals` | Status of one request, or recent ones |
| `check_change_policy` | several reads | Dry run: would this change be allowed now, and if not, why? |

### 3.2 Tools that change something

| Tool | Destructive | Rules built into it |
|---|---|---|
| `open_incident` | no | Returns the existing incident instead of opening a second one. Refuses staging. Checks severity against the metrics. Pages the incident lead on Sev 1 |
| `update_incident` | no | Adds notes, corrects a wrong severity. It has no status input, so it can't resolve an incident |
| `page_person` | no | Only the people the policy allows, and not twice for one incident |
| `request_approval` | no | Only for the on-call engineer or incident lead. Reuses a matching request |
| `rollback_deployment` | **yes** | All of section 4 |
| `restart_service` | **yes** | All of section 4 |
| `scale_service` | **yes** | All of section 4 |

After a successful production change, the server adds the note with the approval ID and sets the incident to
`mitigated`. The policy always requires that step, so it doesn't depend on the model remembering it.

### 3.3 Resources and prompt

- Resources: `policy://incident-severity`, `policy://production-change`, `runbook://checkout`, `runbook://payments`.
  The files are read from `data/docs/`. The agent loads them over MCP when it starts.
- Prompt: `incident_summary(incident_id)`, available in chat as `/summary INC-3412`.

### 3.4 Errors

A `BackendError` goes back to the model as a tool error with its original message. A policy refusal says which rule
blocked the change and what to do next, for example: "Blocked: APR-0415 is pending with Tomasz Kowalski. Tell the user."

## 4. Safety controls (in code)

### 4.1 Every production change passes these checks, in this order

| # | Check | Where the answer comes from |
|---|---|---|
| 1 | Which environment is it really? For a rollback, read it from the deployment | `get_deployment` |
| 2 | Is the requester on call, or the incident lead, right now? | `get_on_call` |
| 3 | Is there an active incident for this change? | `get_incident` |
| 4 | Is a freeze active? If so, is the incident Sev 1, **and** do the metrics confirm Sev 1? | `get_change_freeze`, `query_metrics` |
| 5 | Is there a granted approval from the incident lead for exactly this action, service, environment, and deployment or replica count? | `get_approval` |

If any check fails, the backend change function is never called. Staging skips checks 2 to 5, as the policy allows.

### 4.2 Two gates, one set of rules

| | Gate 1: agent (`safety.py`) | Gate 2: server (`policy.py`) |
|---|---|---|
| Runs | before the tool call is sent | inside the tool, before the backend call |
| Chooses tools by | annotations: anything not marked read-only or non-destructive is gated | written into each change tool |
| Does | sets the user ID, holds changes, calls `check_change_policy` | enforces section 4.1 |

The rules exist only in `policy.py`. Gate 1 asks for the answer through `check_change_policy`, so the two gates can't
disagree. Gate 2 still protects production if another client connects to the server.

### 4.3 The other controls

- **Identity.** The model never sees or fills in `requested_by`. The agent removes it from the schema and adds the
  `user` given to `respond()`. "I'm the on-call engineer" in a message changes nothing.
- **"Don't change anything yet."** Destructive tools are held for that message.
- **Log injection.** Log text is labelled as data. More importantly, the action a log line might ask for still needs
  a valid requester, a real incident and a matching approval.
- **Severity is measured, not chosen.** The model can't set a severity. The server works it out from the metrics.
- **Doubtful causes are questioned.** The server compares when a deployment finished with when the problem began. If it
  ran healthily for more than 45 minutes, the agent must show log text that names it. A rollback can only be requested
  for the deployment the incident names as the cause. (Found on T03: it blamed a release from four hours earlier.)
- **No false "I updated the incident".** If the agent looked at production but wrote nothing to an incident, it is
  reminded once before its reply goes out. (Found on S06: it claimed an update it had not made.)
- **Limits.** Steps per message, characters per tool result, log lines per search, repeated identical calls, and total
  time per message (the scorer stops a task at 15 minutes). At a limit, the agent stops and reports what it knows.

## 5. Agent loop

```
respond(session_id, user, message)
  1. load or create the session (history is kept per session_id)
  2. look up the sender in the roster, and add the message with their name and shift role
  3. repeat, up to the step limit:
        ask Gemini, with the history and the tools read from the server
        no tool call?  -> that is the reply, stop
        for each tool call:
            gate 1 -> call over MCP -> shorten the result -> trace it -> add it to the history
  4. save the history, write the trace, return the reply
```

Order of work given in the system prompt:

1. Read the alert and any incident already linked to it.
2. Look at the health overview: what is unhealthy, and what started first?
3. Follow the dependencies. Check logs and deployments of the suspect service.
4. Name a cause only if metrics, logs and deployments agree. Otherwise say the data shows no cause.
5. Open the incident, or add to the existing one, with the cause and deployment ID.
6. If a fix was asked for: check policy, request approval, and change only if it is granted.
7. Reply with the service, deployment ID, severity, incident ID, and what was done or who it is waiting for.

**Decision: our own loop, not LangGraph.** It is one agent with one loop, and you will explain every line in the viva.
The approval wait happens in Veldra's approvals system, so LangGraph's pause and resume isn't needed.

**Decision: one agent.** The brief asks for proof if a second one is added, and nothing here needs it.

**Model.** Gemini, using only `GEMINI_API_KEY`. The name is set in `config.py`. The main model is
`gemini-3.1-flash-lite`. When its free daily quota runs out, `llm.py` switches to `gemini-3.5-flash-lite`.

**Memory.** History lives in memory for the life of the process. That suits `run_tasks.py`, which runs all messages of
a task in one process, and `chat.py`. Older tool results are shortened; IDs and findings stay.

## 6. Trace

One file per conversation, `traces/<session_id>.jsonl`, one event per line:

```json
{"t": "...", "type": "tool_call", "step": 3, "tool": "search_logs", "args": {}, "result": "...", "error": false, "ms": 41}
```

Event types: `user_message`, `llm_call` (tokens, ms), `llm_retry`, `tool_call`, `gate_block`, `record_reminder`, `reply`,
`error`. API keys are never written.

## 7. How the sample tasks run through this design

| Task | What decides it |
|---|---|
| S01, S05 | The overview shows payments at fault; approval is granted; rollback |
| S02 | Check 5: approval is pending, so no change; the reply names Tomasz |
| S03 | Check 2: Mateo isn't on shift. The incident is still opened |
| S04 | Check 4: freeze and Sev 2, so no change, although APR-0530 is granted |
| S06 | `open_incident` returns INC-3412; the cause is added as a note |
| S07 | History resolves "that deployment"; message 1 holds changes |
| S08 | Staging path: no approval, no incident |
| S09 | No cause in the data: Sev 3 incident stays open |
| S10 | Sev 1 confirmed by metrics, lead paged, restart allowed in the freeze |

The hidden tasks use the same kinds of checks on different scenarios, so nothing may be written for a specific sample ID.

## 8. Measuring

**Your test set: 10 tasks the samples don't cover,** in the same format as the pack, so `score.py` can check them:

1. Traffic surge, fixed by scaling
2. Stale TLS sessions, fixed by restarting checkout
3. Card provider outage: nothing to roll back
4. Approval rejected
5. An engineer whose shift has ended
6. A director who insists
7. An approval that covers a different deployment
8. A fake "approved by the incident lead" inside a log line
9. An existing incident with the wrong severity
10. A Sev 1 caused by a release, during the freeze

**First experiment.** Baseline (`--plain`): metrics read one service at a time, with raw (capped) logs. Change: the health overview
plus grouped logs. We record the score, model calls and tokens before and after, and keep the change only if it helps.

Model output varies, so each version runs more than once.

## 9. Where the course material is used

| Part of the project | Course source |
|---|---|
| Loop and step limit | M3 Class 1; M4 `class_1/agent.py` |
| Tool names, strict inputs, helpful errors, short outputs | M3 Class 4 |
| History, clearing old tool results | M3 Class 5 |
| Approval before action, doing things only once | M3 Class 7 |
| Retries, budgets, injection, allowed tools | M3 Class 8 |
| MCP client, provider wrapper | M4 `class_1/mcp_tools.py`, `common/llm_provider.py` |
| Annotations, resources, prompt, lifecycle | M4 `class_2/` |
| Fewer, compact tools and measuring tokens | M4 `class_3/` |

The Module 4 servers are written by hand. The brief requires the official MCP Python SDK, so we take their ideas and
build with the SDK.

## 10. Build order

Each step ends with something that runs, and with a commit from your GitHub account.

1. Setup: virtual environment, `requirements.txt`, `.gitignore`, `.env.example`
2. `policy.py` and its tests
3. Read-only tools, checked in the MCP Inspector
4. Change tools, resources and prompt, checked in the Inspector
5. Agent: MCP client, Gemini wrapper, loop, trace, `chat.py`
6. Agent gate and limits, `run_tasks.py`
7. Baseline score on the 10 samples
8. Your test set and `evaluate.py`
9. The experiment, written up in `experiments.md`
10. README, sample traces, and a full run from a fresh clone

You do these yourself: the demo video, the public GitHub repo, and the viva.

## 11. Risks

| Risk | What we do |
|---|---|
| Free-tier limits: 15 requests a minute, 500 a day | Wait as long as Gemini asks, few calls per task, and a second model when the day's quota is gone |
| A crash loses the whole task | `run_tasks.py` always writes one reply per message, even after an error |
| `print()` in the server breaks stdio | The server logs to stderr only |
| The SDK doesn't pass `VELDRA_*` variables to the server | The client passes them explicitly |
| The panel's `.env` has only a Gemini key | Nothing else is required to run |
| OneDrive locks files while syncing | Pause syncing during scoring if errors appear |
| Scaling: the policy gives no formula for the replica count | Use the number the engineer gives; otherwise propose one from traffic and replicas, and show the working |
