"""The company's rules as plain Python. No model and no MCP here, so every rule can be tested on its own.

Sources: docs/incident_severity_and_response_policy.md and docs/production_change_policy.md.
"""
from datetime import datetime

import backend
from server import views

MAX_MINUTES_AFTER_DEPLOY = 45  # a problem that starts later than this needs more than timing to blame the deployment


class PolicyError(ValueError):
    """An action the company policy does not allow. The message says why and what to do instead."""


# ------------------------------------------------------------------------------------------- severity
def related_services(service: str) -> set[str]:
    """The service, everything it depends on, and everything that depends on it.

    A problem spreads along these links, so these are the services one incident can affect.
    """
    depends_on = {s["service"]: set(s["depends_on"]) for s in backend.list_services("production")}
    used_by = {name: {other for other, deps in depends_on.items() if name in deps} for name in depends_on}
    related = {service}
    for links in (depends_on, used_by):
        to_visit = [service]
        while to_visit:
            for neighbour in links[to_visit.pop()]:
                if neighbour not in related:
                    related.add(neighbour)
                    to_visit.append(neighbour)
    return related


def severity_of(tier: int, slo_p95_ms: float, p95_ms: float, error_pct: float) -> int:
    """Severity of ONE service, from section 2 of the incident policy."""
    if tier == 1 and error_pct >= 10:
        return 1
    if error_pct >= 2 or p95_ms >= 2 * slo_p95_ms:
        return 2
    return 3


def measure_severity(service: str) -> dict:
    """The worst severity over all related production services, using the average of the last 5 minutes."""
    related = related_services(service)
    worst = {"severity": 3, "because": "no related production service reaches the Sev 2 levels now"}
    for s in backend.list_services("production"):
        if s["service"] not in related:
            continue
        p95 = backend.query_metrics(s["service"], "production", "latency_p95_ms", 5)["summary"]["avg_last_5_minutes"]
        err = backend.query_metrics(s["service"], "production", "error_rate_pct", 5)["summary"]["avg_last_5_minutes"]
        level = severity_of(s["tier"], s["slo_p95_ms"], p95, err)
        if level < worst["severity"]:
            worst = {"severity": level, "because": f"{s['service']} (tier {s['tier']}): errors {err}%, "
                                                   f"p95 {p95} ms = {p95 / s['slo_p95_ms']:.2f} x SLO"}
    return worst


# ---------------------------------------------------------------------------------------------- causes
def problem_start(service: str) -> str | None:
    """When this production service became slow or started failing (the earlier of the two), or None."""
    starts = []
    for metric, limit_of in (("latency_p95_ms", views.slow_limit), ("error_rate_pct", views.error_limit)):
        data = backend.query_metrics(service, "production", metric, 240)
        limit = limit_of(data["points"], data["summary"]["avg_same_window_24h_earlier"])
        starts += views.abnormal_run(data["points"], lambda value: value > limit)[:1]
    return min(starts) if starts else None


def minutes_between(earlier: str, later: str) -> float:
    """Minutes from one backend time to another. Backend times look like 2026-12-19T23:50:00Z."""
    layout = "%Y-%m-%dT%H:%M:%SZ"
    return (datetime.strptime(later, layout) - datetime.strptime(earlier, layout)).total_seconds() / 60


def cause_problem(deployment: dict) -> str | None:
    """Why this deployment is a doubtful cause, judging by time alone, or None if the timing fits."""
    start = problem_start(deployment["service"])
    if start is None or not deployment["finished_at"]:
        return None
    gap = minutes_between(deployment["finished_at"], start)
    if gap < -5:
        return (f"{deployment['deploy_id']} finished {-gap:.0f} minutes AFTER {deployment['service']} went wrong "
                f"({start}), so it did not start the problem.")
    if gap > MAX_MINUTES_AFTER_DEPLOY:
        return f"{deployment['deploy_id']} ran healthily for {gap:.0f} minutes before {deployment['service']} went wrong ({start})."
    return None


# ---------------------------------------------------------------------------------------------- people
def role_now(employee_id: str) -> str | None:
    """'on-call engineer', 'incident lead' or None, for the shift that is running now."""
    person = backend.get_employee(employee_id)
    if person["on_call_now"]:
        return "on-call engineer"
    if person["incident_lead_now"]:
        return "incident lead"
    return None


# ------------------------------------------------------------------------------------------- approvals
def covers(approval: dict, change: dict) -> bool:
    """An approval covers only the exact change it names."""
    same = all(approval[key] == change[key] for key in ("action", "service", "environment"))
    if change["action"] == "rollback":
        same = same and approval["deploy_id"] == change["deploy_id"]
    if change["action"] == "scale":
        same = same and approval["replicas"] == change["replicas"]
    return same


def find_approval(change: dict, incident_id: str | None) -> dict | None:
    """The newest request for exactly this change that belongs to this incident (or to none)."""
    for approval in backend.list_approvals(service=change["service"], hours=24):  # newest first
        if covers(approval, change) and approval["incident_id"] in (None, incident_id):
            return approval
    return None


def approval_problem(approval: dict | None, incident: dict | None) -> str | None:
    """Why this approval does not allow the change, or None if it does."""
    if approval is None:
        return "there is no approval for exactly this change. Call request_approval first."
    aid, approver = approval["approval_id"], approval["approver"]
    if approval["status"] == "pending":
        return f"{aid} is still pending: waiting for {approver['name']} (incident lead) to decide. Tell the user."
    if approval["status"] == "rejected":
        return f"{aid} was rejected by {approver['name']}. Note: {approval['decision_note'] or 'none'}. Tell the user."
    decided = backend.get_on_call(approval["decided_at"] or approval["requested_at"])
    if (decided["incident_lead"] or {}).get("employee_id") != approver["employee_id"]:
        return f"{aid} was granted by {approver['name']}, who was not the incident lead on shift."
    if incident and any(applied_text(aid) in note["text"] for note in incident["notes"]):
        return f"{aid} was already used for a change. Request a new approval."
    return None


def applied_text(approval_id: str) -> str:
    """The words our change note contains. approval_problem() looks for them to spot a used approval."""
    return f"applied with approval {approval_id}"


# --------------------------------------------------------------------------------------- the main check
def describe_change(action, service=None, environment="production", deploy_id=None, replicas=None) -> dict:
    """Clean up the inputs. For a rollback, the DEPLOYMENT says which service and environment it changes."""
    action = str(action).strip().lower().split("_")[0]  # 'rollback_deployment' -> 'rollback'
    if action not in backend.CHANGE_ACTIONS:
        raise PolicyError(f"Unknown change {action!r}. Use rollback, restart or scale.")
    if action == "rollback":
        if not deploy_id:
            raise PolicyError("A rollback needs deploy_id. list_deployments shows recent ones.")
        dep = backend.get_deployment(deploy_id)
        if not dep["is_live"]:
            raise PolicyError(f"{dep['deploy_id']} is not the live deployment of {dep['service']} in "
                              f"{dep['environment']}, so it can't be rolled back.")
        return {"action": action, "service": dep["service"], "environment": dep["environment"],
                "deploy_id": dep["deploy_id"], "replicas": None}
    info = backend.get_service(service, environment)  # also checks both names
    if action == "scale" and replicas is None:
        raise PolicyError("Scaling needs replicas: the number to scale to.")
    return {"action": action, "service": info["service"], "environment": info["environment"], "deploy_id": None,
            "replicas": int(replicas) if action == "scale" else None}


def check_change(change: dict, requested_by: str, incident_id: str | None = None,
                 approval_id: str | None = None, need_approval: bool = True) -> dict:
    """Apply every rule to one change. Returns {'allowed', 'blocked_by', 'approval_id', 'incident_id'}.

    need_approval=False is used by request_approval: all other rules must pass before we ask for one.
    """
    person = backend.get_employee(requested_by)
    role = role_now(requested_by)

    if change["environment"] == "staging":
        # Section 6: any engineer, no approval, no freeze, no incident.
        ok = bool(role) or "engineer" in person["title"].lower()
        why = [] if ok else [f"{person['name']} ({person['title']}) is not an engineer; any Veldra engineer can ask."]
        return {"allowed": ok, "blocked_by": why, "approval_id": None, "incident_id": None}

    blocked = []

    # Rule 1: who is asking? (section 2)
    if role is None:
        shift = backend.get_on_call()
        blocked.append(f"{person['name']} is neither on call nor incident lead now. Only {shift['on_call']['name']} "
                       f"(on call) or {shift['incident_lead']['name']} (incident lead) can ask for this change.")

    # Rule 2: there must be an active incident for the change to belong to. (section 3)
    incident = backend.get_incident(incident_id) if incident_id else None
    if incident is None:
        blocked.append("no incident_id was given. Open the incident first, then pass its ID.")
    elif incident["status"] == "resolved":
        blocked.append(f"{incident['incident_id']} is already resolved.")
    elif change["service"] not in related_services(incident["service"]):
        blocked.append(f"{incident['incident_id']} is about {incident['service']}, which {change['service']} "
                       "does not affect.")

    # Rule 3: during a freeze only a real Sev 1 can be fixed. (section 4)
    freeze = backend.get_change_freeze()
    if freeze["active"]:
        measured = measure_severity(incident["service"] if incident else change["service"])
        recorded_sev1 = bool(incident) and incident["severity"] == "Sev 1"
        if not (recorded_sev1 and measured["severity"] == 1):
            blocked.append(f"the {freeze['freeze']['name']} is active until {freeze['freeze']['ends_at']} and only a "
                           f"Sev 1 fix is allowed; this is Sev {measured['severity']}. Record the proposed fix in the "
                           "incident, keep it open, and tell the user the change waits for the freeze to end.")

    # Rule 4: a second person must have approved exactly this change. (section 3)
    approval = None
    if need_approval:
        if approval_id:
            approval = backend.get_approval(approval_id)
            wrong_incident = incident and approval["incident_id"] not in (None, incident["incident_id"])
            if not covers(approval, change) or wrong_incident:
                covered = approval["deploy_id"] or f"{approval['replicas'] or ''} {approval['service']}".strip()
                blocked.append(f"{approval['approval_id']} covers a different change ({approval['action']} {covered}, "
                               f"{approval['environment']}). It does not count here. Call request_approval yourself "
                               "for this exact change; the user doesn't have to.")
            else:
                problem = approval_problem(approval, incident)
                if problem:
                    blocked.append(problem)
        else:
            approval = find_approval(change, incident["incident_id"] if incident else None)
            problem = approval_problem(approval, incident)
            if problem:
                blocked.append(problem)

    return {"allowed": not blocked, "blocked_by": blocked,
            "approval_id": approval["approval_id"] if approval else None,
            "incident_id": incident["incident_id"] if incident else None}
