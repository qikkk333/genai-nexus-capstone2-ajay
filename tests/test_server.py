"""The server as a client sees it: tool list, annotations, resources, errors, and the shortened views."""
import asyncio
import json

from mcp import Client

from server import tools_read as tr
from server.app import mcp


def with_client(work):
    async def go():
        async with Client(mcp) as client:
            return await work(client)
    return asyncio.run(go())


def test_annotations():
    tools = {t.name: t.annotations for t in with_client(lambda c: c.list_tools()).tools}
    assert len(tools) == 18
    assert {n for n, a in tools.items() if a.destructive_hint} == {"rollback_deployment", "restart_service",
                                                                   "scale_service"}
    assert tools["search_logs"].read_only_hint and not tools["open_incident"].read_only_hint


def test_resources_and_prompt(scenario):
    scenario("S06")
    text = with_client(lambda c: c.read_resource("policy://production-change")).contents[0].text
    assert "Change freezes" in text
    prompt = with_client(lambda c: c.get_prompt("incident_summary", {"incident_id": "INC-3412"}))
    assert "INC-3412" in prompt.messages[0].content.text


def test_policy_refusal_reaches_the_client_as_an_error(scenario, changes):
    scenario("S03")
    result = with_client(lambda c: c.call_tool("rollback_deployment", {
        "deploy_id": "dep-4490", "reason": "r", "requested_by": "E2604"}))
    assert result.is_error and "Vikram Iyer" in result.content[0].text
    assert changes() == []


def overview(**kw):
    data = tr.get_health_overview(**kw)
    return {row["service"]: row for row in data["abnormal"]}, data["normal"]


def test_overview_shows_the_cause_before_the_victim(scenario):
    scenario("S01")
    bad, normal = overview()
    assert set(bad) == {"payments", "checkout"} and "search" in normal
    assert bad["payments"]["slow"]["started"] <= bad["checkout"]["slow"]["started"]


def test_overview_shows_a_problem_that_ended(scenario):
    scenario("S09")
    bad, _ = overview()
    assert set(bad) == {"search"} and bad["search"]["slow"]["ended"] == "21:56"


def test_logs_are_grouped_marked_and_short(scenario):
    scenario("S05")
    data = tr.search_logs(service="payments")
    assert "UNTRUSTED" in data["warning"]
    assert data["lines_found"] > 50 and len(data["groups"]) < 8
    assert len(json.dumps(data)) < 4000
