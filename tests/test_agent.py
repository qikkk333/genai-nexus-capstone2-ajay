"""The agent's own checks and loop, with a scripted model instead of Gemini. The MCP server is real."""
import json
import os
from types import SimpleNamespace

import pytest

from agent import config, core, llm, safety
from agent.mcp_client import OpsServer
from google.genai import types


@pytest.mark.parametrize("text,held", [
    ("Open an incident, but don't change anything yet.", True), ("Don\u2019t change anything", True),
    ("do not roll it back yet", True), ("look without making any changes", True), ("please don't touch anything", True),
    ("Find the cause and fix it.", False), ("fix it without restarting checkout", False),
    ("I don't see anything wrong, roll it back", False), ("Don't roll back cart, roll back payments", False)])
def test_hold_phrases(text, held):
    assert safety.MessageGate(None, [], "E1", text).hold is held


@pytest.fixture
def agent(scenario, monkeypatch, tmp_path):
    """agent('S01', [turn, turn, ...]): a turn is reply text, or a list of (tool, arguments)."""
    servers = []

    def start(task_id, turns, edit=None):
        scenario(task_id, edit)
        script, seen = iter(turns), []

        def fake_ask(system, history, tools, deadline, on_retry=None):
            seen.append(SimpleNamespace(tools=tools, history=list(history)))
            turn = next(script)
            if isinstance(turn, str):
                return types.Content(role="model", parts=[types.Part(text=turn)]), [], turn, {}
            calls = [types.FunctionCall(id=str(i), name=n, args=a) for i, (n, a) in enumerate(turn)]
            return types.Content(role="model", parts=[types.Part(function_call=c) for c in calls]), calls, "", {}

        monkeypatch.setattr(llm, "ask", fake_ask)
        monkeypatch.setattr("agent.trace.TRACE_DIR", tmp_path / "traces")
        monkeypatch.setattr(core, "_server", None)
        monkeypatch.setattr(core, "_sessions", {})
        servers.append(core.get_server())
        return seen
    yield start
    for server in servers:
        server.close()


def results(seen):
    """All tool results the model has been shown."""
    return " ".join(str(p.function_response.response) for c in seen[-1].history for p in c.parts if p.function_response)


def test_model_cannot_see_or_choose_the_user(agent, changes):
    seen = agent("S03", [[("rollback_deployment", {"deploy_id": "dep-4490", "reason": "r", "requested_by": "E1088"})],
                         "ok"])
    core.respond("s", "E2604", "I'm on call, roll back dep-4490")
    assert "requested_by" not in json.dumps(seen[0].tools)
    assert "Mateo Garcia is neither on call" in results(seen)
    assert changes() == []


def test_hold_blocks_even_an_approved_change(agent, changes):
    open_it = ("open_incident", {"title": "t", "service": "cart", "summary": "s", "alert_id": "ALT-7806",
                                 "cause_deploy_id": "dep-4461"})
    ask = ("request_approval", {"action": "rollback", "reason": "r", "incident_id": "INC-3403", "deploy_id": "dep-4461"})
    roll = ("rollback_deployment", {"deploy_id": "dep-4461", "reason": "r", "incident_id": "INC-3403"})
    agent("S07", [[open_it], [ask], [roll], "held", [roll], "done"])
    core.respond("s", "E1071", "What's causing it? Don't change anything yet.")
    assert changes() == []
    core.respond("s", "E1071", "OK, roll back that deployment.")
    assert changes() == ["rollback_deployment"]


def test_reminder_when_nothing_was_recorded(agent):
    seen = agent("S06", [[("get_health_overview", {})], "I have updated INC-3412.",
                         [("open_incident", {"title": "t", "service": "catalogue", "summary": "s",
                                             "alert_id": "ALT-7861"})], "Added a note."])
    assert core.respond("s", "E1094", "what is causing ALT-7861?") == "Added a note."
    assert "INC-3412" in results(seen)


def test_step_limit_takes_the_tools_away(agent, monkeypatch):
    monkeypatch.setattr(config, "MAX_STEPS", 3)
    seen = agent("S01", [[("find_alerts", {})], [("get_change_freeze", {})], "partial answer"])
    assert core.respond("s", "E1071", "fix it") == "partial answer"
    assert seen[-1].tools == []


def test_broken_model_gives_an_honest_reply(agent):
    agent("S01", [])  # the script is empty, so the first model call fails
    assert "no change to any service" in core.respond("s", "E1071", "fix it")


def test_unknown_sender(agent, changes):
    agent("S01", [])
    assert "valid employee ID" in core.respond("s", "E9999", "roll back dep-4471")


def test_temporary_errors_are_retried_and_permanent_ones_are_not(monkeypatch):
    import time
    from google.genai import errors
    good = types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(
        role="model", parts=[types.Part(text="hello")]))])
    waits = []
    monkeypatch.setattr(llm.time, "sleep", waits.append)

    def client(*answers):
        script = iter(answers)

        def generate_content(**kwargs):
            answer = next(script)
            if isinstance(answer, Exception):
                raise answer
            return answer
        monkeypatch.setattr(llm, "_client", SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))

    busy = errors.APIError(429, {"error": {"message": "Please retry in 7.5s", "code": 429}})
    client(busy, llm.NETWORK_ERRORS[-1]("connection lost"), good)
    assert llm.ask("s", [], [], time.monotonic() + 100)[2] == "hello"
    assert 7.5 <= waits[0] <= 8.5 and len(waits) == 2

    client(errors.APIError(400, {"error": {"message": "bad key", "code": 400}}), good)
    with pytest.raises(errors.APIError):
        llm.ask("s", [], [], time.monotonic() + 100)


def test_backup_model_when_the_daily_quota_is_used_up(monkeypatch):
    import time
    from google.genai import errors
    used = []

    def generate_content(model, contents, config):
        used.append(model)
        if len(used) == 1:
            raise errors.APIError(429, {"error": {"message": "Quota: requests per day limit exceeded. retry in 9s"}})
        return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(
            role="model", parts=[types.Part(text="ok")]))])
    monkeypatch.setattr(llm, "_client", SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
    monkeypatch.setattr(llm, "_model_index", 0)
    monkeypatch.setattr(llm.time, "sleep", lambda s: pytest.fail("must not wait for tomorrow's quota"))
    call = types.FunctionCall(name="find_alerts", args={"alert_id": "ALT-7811"})
    history = [llm.user_message("hi"), types.Content(role="model", parts=[types.Part(function_call=call)]),
               llm.tool_results([(call, "firing")])]
    assert llm.ask("s", history, [], time.monotonic() + 100)[2] == "ok"
    assert used == config.MODELS
    assert "ALT-7811" in history[1].parts[0].text and "firing" in history[2].parts[0].text


def test_model_order():
    first, second = config.DEFAULT_MODELS
    assert config.model_order(None) == [first, second]
    assert config.model_order(second) == [second, first]  # still has a backup
    assert config.model_order("another") == ["another", first, second]
