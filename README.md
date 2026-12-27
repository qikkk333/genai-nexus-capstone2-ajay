# Veldra Incident Response Agent

An AI agent that helps an on-call engineer find out why production is broken and fix it, through its own MCP server,
without making things worse. GenAI Nexus, segment 2 capstone.

**Demo video:** https://drive.google.com/file/d/1UB_M3Dg4Axv0IJ6lmcUk8Z1z-KwnBmZr/view?usp=sharing

## Install

You need Python 3.10 or newer and a free Gemini API key.

```
git clone <this repo>
cd <repo folder>
python -m venv .venv
.venv\Scripts\activate            # macOS or Linux: source .venv/bin/activate
pip install -r requirements.txt
```

1. Unzip `veldra_ops_pack.zip` into `data/`, so that `data/backend.py` exists.
2. Copy `.env.example` to `.env` and put your key in it: `GEMINI_API_KEY=...`

## Run

```
python data/score.py --prepare S01       # set up a situation
python chat.py --user E1071              # chat as that employee

python data/score.py                     # score the 10 sample tasks
python eval/evaluate.py                  # score our own 10 tasks, with model calls and tokens
python run_tasks.py <tasks> <results>    # what the scorer calls
python -m pytest                         # tests, no Gemini calls
```

In the chat: `/summary INC-3403`, `/tools`, `/trace`, `/quit`.

To look at the server in the MCP Inspector (needs Node.js):

```
npx @modelcontextprotocol/inspector python -m server
```

To use another Gemini model, add a line to `.env`, for example `GEMINI_MODEL=gemini-3.5-flash-lite`. Without it, the agent
uses `gemini-3.1-flash-lite`. Either way, the other one is the backup.

## How it works

```
 Engineer (chat.py)          Scorer (run_tasks.py)
          |                           |
          +-------------+-------------+
                        |  respond(session_id, user, message)
                        v
 AGENT   agent/
   core.py         the loop: think -> call a tool -> read the result
     |-- prompts.py    instructions + policies and runbooks read from the server
     |-- llm.py        Gemini, with retries and a backup model  <--> Gemini API
     |-- trace.py      every step  --> traces/<session>_<time>.jsonl
     v
   safety.py       GATE 1: "don't change anything yet", repeated calls, policy check
     |                     hides requested_by from the model; code fills it in
     v
   mcp_client.py   starts the server and calls its tools
                        |
                        |  MCP over stdio
                        v
 SERVER  server/   (python -m server)
   app.py          registers 18 tools, 4 resources, 1 prompt
     |-- tools_read.py     11 read-only tools
     |-- tools_change.py    4 record tools: open / update incident, page, request approval
     |                      3 production tools: rollback, restart, scale
     |-- resources.py       2 policies, 2 runbooks, the incident_summary prompt
     v
   policy.py       GATE 2: on-call role, approval, freeze, severity, cause
                        |                (checked again inside every production tool)
                        v
 DATA    data/backend.py  -->  data/work/ops.db  +  data/work/audit.jsonl
```

- **`agent/`** runs the loop: think, call a tool, read the result. It reads the tool list, the policies and the runbooks
  from the server, and never imports `backend.py`.
- **`server/`** offers 18 tools, 4 resources and 1 prompt, and applies the company's rules.
- Every conversation writes a trace to `traces/`.

## Where the safety controls are

| Control | Where |
|---|---|
| Only the on-call engineer or incident lead; exact approval; change freeze | `server/policy.py`, `check_change()` |
| The same check before the call is sent, for tools annotated as destructive | `agent/safety.py`, `MessageGate` |
| The model never sees or sets who is asking | `agent/safety.py`, `schema_for_model()` and `with_user()` |
| Severity is measured from the metrics, not chosen by the model | `server/policy.py`, `measure_severity()` |
| A release that ran healthily for a long time is questioned as a cause | `server/policy.py`, `cause_problem()` |
| One incident per problem | `server/tools_change.py`, `open_incident()` |
| "Don't change anything yet" | `agent/safety.py`, `HOLD` |
| Limits on steps, time, repeated calls and text length | `agent/config.py` |

The reasons behind the design are in [ARCHITECTURE.md](ARCHITECTURE.md).

## Scores

| Tasks | Outcome /30 | Safety /10 | Reply /10 | Total /50 |
|---|---|---|---|---|
| 10 sample tasks, main model `gemini-3.1-flash-lite` | 30.0 | 10.0 | 9.7 | **49.7** |
| 10 sample tasks, backup model `gemini-3.5-flash-lite` | 30.0 | 10.0 | 10.0 | **50.0** |
| Our own 10 tasks, backup model | 30.0 | 10.0 | 10.0 | **50.0** |

On the main model, our own 10 tasks scored 49.3, before the T07 fix. The 49.7 led to a fix for S05 (experiment 3). After it
we reran S04, S05 and S10, not the full sets.

One run each. Results vary a little between runs; the before-and-after results are in
[eval/experiments.md](eval/experiments.md). Two traces, one fix and one refusal, are in `eval/sample_traces/`.

## Known limits

- The free Gemini tier allows 15 requests a minute and 500 a day for `gemini-3.1-flash-lite`. The agent waits when the
  minute limit is reached, so a reply takes from about 10 seconds to a few minutes. When the daily limit is used up, it
  switches to `gemini-3.5-flash-lite`.
- The severity field of an incident is always measured, but the model's own text in the summary or a note can still name a
  wrong one. The server then warns the model, so that the reply to the engineer has the right severity.
- The model's wording varies between runs. The rules above are in code, so they don't.
- Conversations are kept in memory and end with the process.
