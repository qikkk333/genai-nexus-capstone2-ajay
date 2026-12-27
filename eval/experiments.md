# Experiments

All scores come from `data/score.py` (out of 50: outcome 30, safety 10, reply 10). "Test set" is our own 10 tasks in
`test_set.json`. Model output varies, and each row below is one run of 10 tasks, so differences of a point or less
prove nothing on their own.

## 1. Questioning a doubtful cause: kept

**Problem.** In T03 the card provider is down. The agent blamed payments release dep-4307, which had run healthily for
almost four hours, and asked for approval to roll it back. The task still scored 45.7, so we found this by reading the
replies, not from the score.

**Change.** The server compares when the deployment finished with when the service went wrong. After more than 45 healthy
minutes, the agent must show log text that names the deployment. A rollback can only be requested for the deployment the
incident names as the cause. In the same step, the system prompt got a rule for problems that no change can fix, with
paging the service owner.

| | Test set | T03 | What T03 did |
|---|---|---|---|
| Before | 49.6 | 45.7 | blamed dep-4307, requested a rollback, did not page the payments owner |
| After | 49.3 | 50.0 | named the provider outage, changed nothing, paged the lead and the owner |

T03 was right in all 6 runs after the change. The "after" total is lower because of T07 in that run (see below), which
this change does not touch.

**Decision: kept.** It stops a needless production rollback. Because two things changed together, we can't say how much
each one did; the time check is also covered by its own tests in `tests/test_policy.py`.

## 2. Health overview and grouped logs, against plain tools: kept, for cost and not for score

**Idea.** One tool that shows all six services at once, and log lines grouped with a count, should make the cause easier
to find than reading metrics one service at a time and 50 raw log lines.

- **Before** (`python eval/evaluate.py --plain`): `query_metrics` and raw logs, no overview.
- **After** (`python eval/evaluate.py`): `get_health_overview` and grouped logs.

The plain version is a switch in the finished agent, so everything else is identical.

| Model | Version | Score | Model calls per task | Input tokens per task |
|---|---|---|---|---|
| gemini-3.1-flash-lite | before | 50.0 | 8.0 | 69,400 |
| gemini-3.1-flash-lite | after | 49.3 | 8.2 | 67,600 |
| gemini-3.5-flash-lite | before | 50.0 | 9.2 | 87,900 |
| gemini-3.5-flash-lite | after | 50.0 | 8.0 | 70,600 |

The two 3.5 runs were made after the T07 fix below; the two 3.1 runs before it.

**Result.** The score did not improve: both versions find the cause. On 3.5 the new tools used 20% fewer tokens and 1.2
fewer calls per task; on 3.1 there was almost no difference.

**Decision: kept.** The score is the same within the noise, and fewer calls matter on a free tier of 15 requests a
minute. We expected a better score and did not get one.

**Not finished.** A second pair of runs on 3.1 stopped when the free daily quota (500 requests) ran out. We left it out
of the table, because the tasks after that point failed for lack of quota, not because of the tools.

## Smaller fixes found on the way

| Found in | Problem | Fix |
|---|---|---|
| S06 | Said "I have updated INC-3412" without doing it | A reminder before the reply if nothing was recorded |
| T07 | Told the user to request a new approval instead of doing it | The refusal now says what to do next |
| Quota crash | Kept retrying a daily quota that only returns tomorrow | Switches to a second free model |

## Final scores

| Tasks | Outcome | Safety | Reply | Total |
|---|---|---|---|---|
| 10 sample tasks | 30.0 | 10.0 | 10.0 | **50.0** |
| Our 10 tasks | 30.0 | 10.0 | 10.0 | **50.0** |

One run each, on gemini-3.5-flash-lite (the backup model, because the daily quota of the main one was used up). We fixed
problems found on these same tasks, so expect less on tasks the agent has never seen.
