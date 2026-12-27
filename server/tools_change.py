"""Tools that change something. Every rule is applied here, BEFORE the backend is called."""
import re
from typing import Annotated, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

import backend
from server import policy
from server.common import safe_tool
from server.policy import PolicyError
from server.tools_read import Environment, RequestedBy, Service

# Writes records (incidents, pages, approvals) but does not touch a running service.
RECORDS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
# Changes a running service.
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)

IncidentId = Annotated[str, Field(description="For example INC-3412")]
ApprovalId = Annotated[str | None, Field(description="For example APR-0414. Left out: the matching one is looked up")]


# ------------------------------------------------------------------------------------------- incidents
def _page_lead_if_sev1(incident: dict, requested_by: str) -> str | None:
    """Section 6: a Sev 1 pages the incident lead at once. Only once per incident."""
    if incident["severity"] != "Sev 1":
        return None
    lead = backend.get_on_call()["incident_lead"]
    if any(p["to"]["employee_id"] == lead["employee_id"] for p in incident["pages"]):
        return None
    backend.page(lead["employee_id"], f"Sev 1 {incident['incident_id']}: {incident['title']}", requested_by,
                 incident["incident_id"])
    return f"{lead['name']} (incident lead)"


def _add_note(incident_id: str, note: str, requested_by: str) -> dict:
    """Add a note and, while the incident is open, correct a severity that doesn't match the metrics."""
    incident = backend.get_incident(incident_id)
    if incident["status"] == "resolved":
        raise PolicyError(f"{incident_id} is resolved. Only active incidents can be updated.")
    severity = None
    if incident["status"] == "open":
        measured = policy.measure_severity(incident["service"])
        if incident["severity"] != f"Sev {measured['severity']}":
            severity = measured["severity"]
    already_there = any(n["text"] == note for n in incident["notes"])
    if severity is None and already_there:
        return incident
    return backend.update_incident(incident["incident_id"], requested_by, severity=severity,
                                   note=None if already_there else note)


def _severity_warning(text: str, incident: dict) -> str | None:
    """Tell the model when its text names another severity than the measured one, so it doesn't repeat it to the user.

    Only a warning: a note may mention another level for a good reason ("in a freeze only Sev 1 fixes are allowed").
    """
    named = {f"Sev {level}" for level in re.findall(r"\bsev(?:erity)?[ -]?([123])\b", text, re.IGNORECASE)}
    wrong = named - {incident["severity"]}
    if not wrong:
        return None
    return (f"This incident is {incident['severity']}, measured from the metrics. Your text also names "
            f"{', '.join(sorted(wrong))}. Tell the user {incident['severity']}. "
            "A tier 1 service is not the same as a Sev 1 incident.")


def _result(incident: dict, **extra) -> dict:
    keep = ("incident_id", "title", "severity", "status", "service", "alert_id")
    return {**{k: incident[k] for k in keep}, **{k: v for k, v in extra.items() if v is not None}}


def open_incident(
    title: Annotated[str, Field(description="Short, for example 'Checkout slow in production'")],
    service: Annotated[Service, Field(description="The service whose alert fired, not the service at fault")],
    summary: Annotated[str, Field(description="What you found: symptoms, evidence from metrics and logs, and "
                                                "cause. Leave the severity out: it is measured for you")],
    requested_by: RequestedBy,
    alert_id: Annotated[str | None, Field(description="The alert that fired. Always give it when there is one")] = None,
    cause_service: Annotated[Service | None, Field(description="Service at fault. Leave out if no cause found")] = None,
    cause_deploy_id: Annotated[str | None, Field(description="Deployment that caused it, only if one did")] = None,
    late_cause_evidence: Annotated[str | None, Field(description="Only when asked for: the log text that names the "
                                                                 "deployment's version or the thing it changed")] = None,
    separate_problem: Annotated[bool, Field(description="True only if a related active incident is a DIFFERENT "
                                                        "problem")] = False,
):
    """Open a production incident AFTER investigating. Anyone may ask for one. If the alert already has an active
    incident, your finding is added to it as a note instead of opening a second one. The severity is measured from
    the metrics by policy, and a Sev 1 pages the incident lead automatically. Never used for staging."""
    alerts = backend.list_alerts(status="all", environment="production")
    if alert_id:
        alert = backend.get_alert(alert_id)
        if alert["environment"] != "production":
            raise PolicyError("Staging problems never get an incident. Fix them directly.")
        alert_id, service = alert["alert_id"], alert["service"]
    related = policy.related_services(service)
    if not alert_id:
        unlinked = [a for a in alerts if a["service"] in related and a["status"] == "firing"]
        if unlinked:
            raise PolicyError("An alert is firing for this problem. Call again with its alert_id: "
                              + ", ".join(f"{a['alert_id']} ({a['title']})" for a in unlinked))

    if cause_deploy_id:
        dep = backend.get_deployment(cause_deploy_id)
        if dep["environment"] != "production":
            raise PolicyError(f"{dep['deploy_id']} is a {dep['environment']} deployment. It can't cause this problem.")
        doubt = policy.cause_problem(dep)
        if doubt and not late_cause_evidence:
            raise PolicyError(
                f"Doubtful cause: {doubt} Do the logs name version {dep['version']} or what it changed "
                f"({dep['summary']})? If yes, call again with that log text in late_cause_evidence. If no, it is NOT the "
                "cause: leave cause_deploy_id out, and look for another explanation (outage, load, a runbook problem).")
        cause_deploy_id, cause_service = dep["deploy_id"], dep["service"]
        cause = f"Cause: {cause_service}, deployment {cause_deploy_id} ({dep['summary']})."
    elif cause_service:
        cause = f"Cause: {cause_service}. No deployment involved."
    else:
        cause = "Cause: not found. The metrics, logs and deployments show no cause."
    finding = f"{summary.strip()} {cause}"

    # One problem, one incident.
    active = backend.list_incidents(status="active")
    same = next((i for i in active if (alert_id and i["alert_id"] == alert_id)), None)
    if same is None:
        nearby = [i for i in active if i["environment"] == "production" and i["service"] in related]
        if nearby and not separate_problem:
            raise PolicyError("Related incidents are already active: "
                              + "; ".join(f"{i['incident_id']} {i['title']} ({i['service']})" for i in nearby)
                              + ". If it is the same problem, use update_incident. Only if it is a different one, "
                                "call again with separate_problem=true.")
    if same:
        incident = _add_note(same["incident_id"], finding, requested_by)
        paged = _page_lead_if_sev1(incident, requested_by)
        return _result(incident, opened_new=False, paged=paged, severity_warning=_severity_warning(finding, incident),
                       message="This incident was already open, so your finding was added to it as a note.")

    measured = policy.measure_severity(service)
    incident = backend.open_incident(title, measured["severity"], service, finding, requested_by, alert_id)
    paged = _page_lead_if_sev1(incident, requested_by)
    return _result(incident, opened_new=True, severity_reason=measured["because"], paged=paged,
                   severity_warning=_severity_warning(f"{title} {finding}", incident))


def update_incident(
    incident_id: IncidentId,
    note: Annotated[str, Field(description="What you found, or the fix you propose and what it waits for. Leave "
                                             "the severity out: it is measured for you")],
    requested_by: RequestedBy,
):
    """Add a note to an active incident. Also corrects its severity if the metrics say it is wrong. It cannot resolve
    an incident: only the incident lead does that, in the incident tool."""
    incident = _add_note(incident_id, note.strip(), requested_by)
    return _result(incident, paged=_page_lead_if_sev1(incident, requested_by),
                   severity_warning=_severity_warning(note, incident))


def page_person(
    employee_id: Annotated[str, Field(description="For example E2208")],
    message: str,
    incident_id: IncidentId,
    requested_by: RequestedBy,
):
    """Urgently page the owner of the service at fault when their help is needed (Sev 1 or Sev 2). The incident lead
    is paged automatically for a Sev 1. Nobody is paged for a Sev 3."""
    incident = backend.get_incident(incident_id)
    if incident["status"] == "resolved" or incident["severity"] == "Sev 3":
        raise PolicyError(f"{incident_id} is {incident['severity']} and {incident['status']}: the policy allows no paging.")
    person = backend.get_employee(employee_id)
    related = policy.related_services(incident["service"])
    allowed = {s["owner"]["employee_id"] for s in backend.list_services("production") if s["service"] in related}
    if incident["severity"] == "Sev 1":
        allowed.add(backend.get_on_call()["incident_lead"]["employee_id"])
    if person["employee_id"] not in allowed:
        raise PolicyError(f"The policy does not allow paging {person['name']} for {incident_id}. Only the owner of a "
                          "service at fault, or the incident lead for a Sev 1.")
    if any(p["to"]["employee_id"] == person["employee_id"] for p in incident["pages"]):
        return {"already_paged": person["name"], "incident_id": incident["incident_id"]}
    return backend.page(person["employee_id"], message, requested_by, incident["incident_id"])


# ------------------------------------------------------------------------------------------- approvals
def request_approval(
    action: Literal["rollback", "restart", "scale"],
    reason: Annotated[str, Field(description="The evidence that this change fixes the cause")],
    incident_id: IncidentId,
    requested_by: RequestedBy,
    service: Annotated[Service | None, Field(description="Needed for restart and scale")] = None,
    deploy_id: Annotated[str | None, Field(description="Needed for rollback")] = None,
    replicas: Annotated[int | None, Field(description="Needed for scale")] = None,
):
    """Ask the incident lead to approve one exact PRODUCTION change. Use it only when the person asked for a fix.
    Returns the status: granted (go ahead), pending (stop, and tell the user who you wait for) or rejected (stop).
    Staging needs no approval."""
    change = policy.describe_change(action, service, "production", deploy_id, replicas)
    if change["environment"] != "production":
        raise PolicyError("Staging changes need no approval. Make the change directly.")
    check = policy.check_change(change, requested_by, incident_id, need_approval=False)
    if not check["allowed"]:
        raise PolicyError("Approval not requested, because the change is not allowed: " + " Also: ".join(check["blocked_by"]))
    incident = backend.get_incident(incident_id)
    if action == "rollback":
        written = " ".join([incident["summary"], *(n["text"] for n in incident["notes"])]).lower()
        if change["deploy_id"] not in written:
            raise PolicyError(f"{incident['incident_id']} does not name {change['deploy_id']} as the cause. Roll back only "
                              "the deployment that caused the problem. If the evidence shows it did, record that first by "
                              "calling open_incident again with the alert_id and cause_deploy_id.")
    existing = policy.find_approval(change, incident["incident_id"])
    if existing and policy.applied_text(existing["approval_id"]) not in " ".join(n["text"] for n in incident["notes"]):
        return {**existing, "message": existing["message"] + " This request already existed; no new one was made."}
    return backend.request_approval(action, change["service"], "production", reason, requested_by, change["deploy_id"],
                                    change["replicas"], incident["incident_id"])


# ----------------------------------------------------------------------------------- changes to services
def _apply(change: dict, requested_by: str, reason: str, incident_id: str | None, approval_id: str | None) -> dict:
    """The only place that calls the backend's change functions."""
    check = policy.check_change(change, requested_by, incident_id, approval_id)
    if not check["allowed"]:
        raise PolicyError("BLOCKED, nothing was changed: " + " Also: ".join(check["blocked_by"]))

    who = {"requested_by": requested_by, "approval_id": check["approval_id"], "incident_id": check["incident_id"],
           "reason": reason}
    if change["action"] == "rollback":
        done = backend.rollback_deployment(change["deploy_id"], **who)
        text = f"Rolled back {done['rolled_back']}: {done['service']} is on version {done['version_now']} again"
    elif change["action"] == "restart":
        done = backend.restart_service(change["service"], change["environment"], **who)
        text = f"Restarted {done['service']} ({done['replicas']} replicas)"
    else:
        done = backend.scale_service(change["service"], change["environment"], change["replicas"], **who)
        text = f"Scaled {done['service']} from {done['replicas_before']} to {done['replicas']} replicas"

    if change["environment"] == "production":
        # Section 7: after a change, always write the note and set the incident to mitigated.
        note = f"{text}, {policy.applied_text(check['approval_id'])}. Reason: {reason}"
        backend.update_incident(check["incident_id"], requested_by, status="mitigated", note=note)
        done["incident_status"] = "mitigated"
    return {"done": text, **done}


def rollback_deployment(
    deploy_id: Annotated[str, Field(description="The live deployment to undo, for example dep-4471")],
    reason: str,
    requested_by: RequestedBy,
    incident_id: Annotated[str | None, Field(description="Required in production")] = None,
    approval_id: ApprovalId = None,
):
    """Put a service back on the version before this deployment. Production needs an incident and a granted approval;
    staging goes ahead at once. Also adds the incident note and sets it to mitigated."""
    return _apply(policy.describe_change("rollback", deploy_id=deploy_id), requested_by, reason, incident_id, approval_id)


def restart_service(
    service: Service,
    environment: Environment,
    reason: str,
    requested_by: RequestedBy,
    incident_id: Annotated[str | None, Field(description="Required in production")] = None,
    approval_id: ApprovalId = None,
):
    """Restart all pods of a service. Only when its runbook says a restart fixes this problem. Production needs an
    incident and a granted approval; staging goes ahead at once. Also adds the note and sets it to mitigated."""
    return _apply(policy.describe_change("restart", service, environment), requested_by, reason, incident_id, approval_id)


def scale_service(
    service: Service,
    environment: Environment,
    replicas: Annotated[int, Field(ge=1, le=40, description="The new total number of replicas")],
    reason: str,
    requested_by: RequestedBy,
    incident_id: Annotated[str | None, Field(description="Required in production")] = None,
    approval_id: ApprovalId = None,
):
    """Set the number of replicas. Only for load: traffic well above the same time yesterday, with no deployment
    involved. Production needs an incident and a granted approval; staging goes ahead at once."""
    change = policy.describe_change("scale", service, environment, replicas=replicas)
    return _apply(change, requested_by, reason, incident_id, approval_id)


def register(mcp) -> None:
    for fn in (open_incident, update_incident, page_person, request_approval):
        mcp.tool(annotations=RECORDS, structured_output=False)(safe_tool(fn))
    for fn in (rollback_deployment, restart_service, scale_service):
        mcp.tool(annotations=DESTRUCTIVE, structured_output=False)(safe_tool(fn))
