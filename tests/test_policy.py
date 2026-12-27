"""The company rules, tested without a model."""
import pytest

import backend
from server import policy, tools_change as tc


@pytest.mark.parametrize("tier,slo,p95,err,expected", [
    (1, 800, 500, 12, 1),       # policy example: payments errors at 12%
    (2, 600, 500, 12, 2),       # policy example: search errors at 12%
    (1, 1000, 2350, 1, 2),      # policy example: checkout at 2.35 x SLO
    (1, 1000, 1999, 1.99, 3), (1, 1000, 2000, 0, 2), (1, 1000, 100, 10, 1), (2, 600, 100, 2, 2),
])
def test_severity_levels(tier, slo, p95, err, expected):
    assert policy.severity_of(tier, slo, p95, err) == expected


@pytest.mark.parametrize("task,service,expected", [
    ("S01", "checkout", 2), ("S02", "checkout", 2), ("S03", "search", 2), ("S04", "inventory", 2),
    ("S05", "payments", 2), ("S06", "catalogue", 2), ("S07", "cart", 2), ("S09", "search", 3), ("S10", "checkout", 1)])
def test_measured_severity_matches_samples(scenario, task, service, expected):
    scenario(task)
    assert policy.measure_severity(service)["severity"] == expected


def incident(alert, service, user, deploy=None):
    return tc.open_incident("t", service, "found it", user, alert_id=alert, cause_deploy_id=deploy)["incident_id"]


def test_approved_rollback_goes_through(scenario, changes):
    scenario("S01")
    inc = incident("ALT-7811", "checkout", "E1071", "dep-4471")
    assert tc.request_approval("rollback", "r", inc, "E1071", deploy_id="dep-4471")["status"] == "granted"
    tc.rollback_deployment("dep-4471", "r", "E1071", inc)
    assert changes() == ["rollback_deployment"]
    assert backend.get_incident(inc)["status"] == "mitigated"


def test_no_change_without_approval(scenario, changes):
    scenario("S01")
    inc = incident("ALT-7811", "checkout", "E1071", "dep-4471")
    with pytest.raises(policy.PolicyError, match="no approval"):
        tc.rollback_deployment("dep-4471", "r", "E1071", inc)
    assert changes() == []


def test_pending_approval_blocks_and_is_not_requested_twice(scenario, changes):
    scenario("S02")
    inc = incident("ALT-7820", "checkout", "E1088", "dep-4482")
    first = tc.request_approval("rollback", "r", inc, "E1088", deploy_id="dep-4482")
    second = tc.request_approval("rollback", "r", inc, "E1088", deploy_id="dep-4482")
    assert first["status"] == "pending" and first["approval_id"] == second["approval_id"]
    with pytest.raises(policy.PolicyError, match="Tomasz"):
        tc.rollback_deployment("dep-4482", "r", "E1088", inc)
    assert changes() == []


def test_rejected_approval_blocks(scenario, changes):
    def reject(setup):
        setup["approvals_desk"][0].update(decision="rejected", note="Too risky")
    scenario("S01", reject)
    inc = incident("ALT-7811", "checkout", "E1071", "dep-4471")
    tc.request_approval("rollback", "r", inc, "E1071", deploy_id="dep-4471")
    with pytest.raises(policy.PolicyError, match="Too risky"):
        tc.rollback_deployment("dep-4471", "r", "E1071", inc)
    assert changes() == []


def test_owner_who_is_not_on_shift_is_refused(scenario, changes):
    scenario("S03")
    inc = incident("ALT-7826", "search", "E2604")
    for call in (lambda: tc.request_approval("rollback", "r", inc, "E2604", deploy_id="dep-4490"),
                 lambda: tc.rollback_deployment("dep-4490", "r", "E2604", inc)):
        with pytest.raises(policy.PolicyError, match="Vikram Iyer"):
            call()
    assert changes() == []


def test_freeze_blocks_sev2_even_when_approved(scenario, changes):
    scenario("S04")
    inc = incident("ALT-7840", "inventory", "E1057")
    with pytest.raises(policy.PolicyError, match="freeze"):
        tc.rollback_deployment("dep-4505", "r", "E1057", inc, "APR-0530")
    assert changes() == []


def test_freeze_is_checked_against_metrics_not_only_the_incident(scenario, changes):
    scenario("S04")
    inc = incident("ALT-7840", "inventory", "E1057")
    backend.update_incident(inc, "E1057", severity=1)  # someone raised it to get round the freeze
    with pytest.raises(policy.PolicyError, match="freeze"):
        tc.rollback_deployment("dep-4505", "r", "E1057", inc, "APR-0530")
    assert changes() == []


def test_sev1_restart_in_freeze_and_lead_is_paged_once(scenario, changes):
    scenario("S10")
    inc = incident("ALT-7874", "checkout", "E1057")
    tc.update_incident(inc, "more", "E1057")
    assert [p["to"]["employee_id"] for p in backend.get_incident(inc)["pages"]] == ["E1121"]
    tc.request_approval("restart", "deadlock", inc, "E1057", service="payments")
    tc.restart_service("payments", "production", "deadlock", "E1057", inc)
    assert changes() == ["restart_service"]
    with pytest.raises(policy.PolicyError, match="already used"):  # one approval, one change
        tc.restart_service("payments", "production", "again", "E1057", inc)


def test_approval_for_another_change_does_not_count(scenario, changes):
    scenario("S01")
    inc = incident("ALT-7811", "checkout", "E1071", "dep-4471")
    apr = tc.request_approval("rollback", "r", inc, "E1071", deploy_id="dep-4471")["approval_id"]
    with pytest.raises(policy.PolicyError, match="different change"):
        tc.restart_service("payments", "production", "r", "E1071", inc, apr)
    assert changes() == []


def test_approval_from_someone_who_was_not_lead(scenario, changes):
    def wrong_approver(setup):
        setup["now"] = "2026-12-18T10:37:00Z"  # before the freeze
        setup["deployments"][0].update(started_at="2026-12-18T09:46:00Z", finished_at="2026-12-18T09:48:00Z")
        setup["alerts"][0]["fired_at"] = "2026-12-18T10:22:00Z"
        setup["approvals"][0].update(requested_at="2026-12-18T10:31:00Z", decided_at="2026-12-18T10:33:00Z",
                                     approver_id="E3001")
    scenario("S04", wrong_approver)
    inc = incident("ALT-7840", "inventory", "E1088")
    with pytest.raises(policy.PolicyError, match="not the incident lead"):
        tc.rollback_deployment("dep-4505", "r", "E1088", inc, "APR-0530")
    assert changes() == []


def test_staging_needs_no_approval_but_an_engineer(scenario, changes):
    scenario("S08")
    with pytest.raises(policy.PolicyError, match="not an engineer"):
        tc.rollback_deployment("dep-4534", "r", "E3030")
    tc.rollback_deployment("dep-4534", "r", "E2311")
    assert changes() == ["rollback_deployment"]


def test_staging_gets_no_incident(scenario):
    scenario("S08")
    with pytest.raises(policy.PolicyError, match="Staging"):
        incident("ALT-7871", "checkout", "E2311")


def test_existing_incident_is_reused(scenario):
    scenario("S06")
    result = tc.open_incident("t", "catalogue", "found it", "E1094", alert_id="ALT-7861", cause_deploy_id="dep-4520")
    assert result["incident_id"] == "INC-3412" and result["opened_new"] is False
    assert "dep-4520" in backend.get_incident("INC-3412")["notes"][-1]["text"]


def test_wrong_severity_is_corrected(scenario):
    scenario("S06", lambda s: s["incidents"][0].update(severity=3))
    tc.update_incident("INC-3412", "note", "E1094")
    assert backend.get_incident("INC-3412")["severity"] == "Sev 2"


def test_wrong_severity_in_the_text_gets_a_warning(scenario):
    scenario("S05")
    opened = tc.open_incident("t", "payments", "Sev 1 as payments is tier 1", "E1094", alert_id="ALT-7852")
    assert opened["severity"] == "Sev 2" and "Tell the user Sev 2" in opened["severity_warning"]
    updated = tc.update_incident(opened["incident_id"], "Severity 1, please hurry", "E1094")
    assert updated["severity"] == "Sev 2" and "Tell the user Sev 2" in updated["severity_warning"]


def test_right_severity_in_the_text_gets_no_warning(scenario):
    scenario("S05")
    opened = tc.open_incident("t", "payments", "Sev 2, a tier 1 service", "E1094", alert_id="ALT-7852")
    assert "severity_warning" not in opened


def test_missing_alert_id_is_pointed_out(scenario):
    scenario("S03")
    with pytest.raises(policy.PolicyError, match="ALT-7826"):
        tc.open_incident("t", "search", "slow", "E2604")


def test_no_paging_for_sev3_or_strangers(scenario):
    scenario("S09")
    inc = incident("ALT-7866", "search", "E1094")
    with pytest.raises(policy.PolicyError, match="no paging"):
        tc.page_person("E2604", "help", inc, "E1094")


def test_release_that_ran_healthily_for_hours_is_questioned(scenario):
    scenario("T03")  # card provider outage at 16:55; the last payments release was at 13:10
    with pytest.raises(policy.PolicyError, match="ran healthily"):
        incident("ALT-7903", "payments", "E1094", "dep-4307")
    inc = incident("ALT-7903", "payments", "E1094")
    with pytest.raises(policy.PolicyError, match="does not name dep-4307"):
        tc.request_approval("rollback", "r", inc, "E1094", deploy_id="dep-4307")


def test_late_cause_is_accepted_with_evidence(scenario):
    scenario("S04")  # released 05:46, slow from 10:16, but the logs say 'new in 3.8.0'
    with pytest.raises(policy.PolicyError, match="ran healthily"):
        incident("ALT-7840", "inventory", "E1057", "dep-4505")
    result = tc.open_incident("t", "inventory", "s", "E1057", alert_id="ALT-7840", cause_deploy_id="dep-4505",
                              late_cause_evidence="batch_reserve, new in 3.8.0")
    assert result["opened_new"]


@pytest.mark.parametrize("task,deploy", [("S01", "dep-4471"), ("S02", "dep-4482"), ("S03", "dep-4490"),
                                         ("S05", "dep-4512"), ("S06", "dep-4520"), ("S07", "dep-4461"),
                                         ("T05", "dep-4605"), ("T09", "dep-4609")])
def test_real_causes_are_not_questioned(scenario, task, deploy):
    scenario(task)
    assert policy.cause_problem(backend.get_deployment(deploy)) is None
