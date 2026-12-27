"""respond(session_id, user, message): every message goes through this function."""
import json
import time

from agent import config, llm, safety
from agent.mcp_client import OpsServer
from agent.prompts import system_prompt
from agent.trace import Trace

_server = None      # one MCP server per process, started on the first message
_sessions = {}      # session_id -> Session


class Session:
    """One conversation: its history (in Gemini's format) and its trace file."""

    def __init__(self, session_id: str):
        self.history = []
        self.trace = Trace(session_id)
        self.recorded = False  # has anything been written to an incident in this conversation?


def get_server() -> OpsServer:
    global _server
    if _server is None:
        _server = OpsServer()
        _server.tool_list = _server.tools()
        has_overview = any(t.name == "get_health_overview" for t in _server.tool_list)
        _server.system = system_prompt(_server.documents(), has_overview)
    return _server


def respond(session_id: str, user: str, message: str) -> str:
    """Answer one message from one employee. A new session_id starts a new conversation."""
    session = _sessions.setdefault(session_id, None) or Session(session_id)
    _sessions[session_id] = session
    user = user.strip().upper()
    session.trace.write("user_message", user=user, text=message)
    started = time.monotonic()
    done = []  # texts of the changes that really happened, for an honest answer if something breaks
    try:
        reply = _run_loop(session, user, message, started + config.MAX_SECONDS, done)
    except UnknownSender as exc:
        reply = f"I can't help without a valid employee ID. {exc}"
    except Exception as exc:
        session.trace.write("error", error=f"{type(exc).__name__}: {exc}")
        reply = ("I had to stop because of a technical problem, so this is incomplete. "
                 + ("Done so far: " + "; ".join(done) + ". " if done else "I made no change to any service. ")
                 + "Please check the incident before going on, and ask me again.")
    session.trace.write("reply", text=reply, seconds=round(time.monotonic() - started, 1))
    return reply


RECORD_REMINDER = ("[System check] Nothing has been written to an incident in this conversation, so don't say it has. If a "
                   "production alert fired for this problem, call open_incident now with your finding (if one is already "
                   "open, it adds a note to it). If no record is needed, give your reply again.")


def _sender(server, user: str) -> str:
    """Name and shift role from the roster, looked up by code for every message."""
    text, is_error = server.call("get_on_call", {safety.USER_FIELD: user})
    if is_error:
        raise UnknownSender(text)
    roster = json.loads(text)
    person = roster["person_asking"]
    return (f"[Verified sender: {user} {person['name']}, {person['title']}, {person['role_now']}. "
            f"On call now: {roster['on_call']['name']}. Incident lead now: {roster['incident_lead']['name']}. "
            f"Time: {roster['at']}]")


class UnknownSender(Exception):
    pass


def _run_loop(session: Session, user: str, message: str, deadline: float, done: list) -> str:
    server = get_server()
    gate = safety.MessageGate(server, server.tool_list, user, message)
    menu = [{"name": t.name, "description": t.description, "schema": safety.schema_for_model(t.schema)}
            for t in server.tool_list]
    _shorten_old_results(session.history)
    session.history.append(llm.user_message(f"{_sender(server, user)}\n{message}"))
    reminded = False

    for step in range(1, config.MAX_STEPS + 1):
        # On the last step, or when time runs short, take the tools away: the model has to answer with what it knows.
        last = step == config.MAX_STEPS or time.monotonic() > deadline - 45
        if last:
            session.history.append(llm.user_message(
                "[System limit reached] Reply now with what you found and what was and wasn't done."))

        # THINK
        t0 = time.monotonic()
        content, calls, text, tokens = llm.ask(
            server.system, session.history, [] if last else menu, deadline,
            on_retry=lambda why, wait: session.trace.write("llm_retry", why=why, wait_seconds=wait))
        session.history.append(content)
        session.trace.write("llm_call", step=step, model=llm.current_model(), ms=_ms(t0), tokens=tokens, text=text,
                            tools_asked=[c.name for c in calls])
        if not calls and not last and not reminded and gate.looked_at_production and not session.recorded:
            reminded = True
            session.trace.write("record_reminder", step=step, held_reply=text)
            session.history.append(llm.user_message(RECORD_REMINDER))
            continue
        if not calls or last:
            return text or "I reached my limit before I could finish. Please check the incident."

        # ACT, then OBSERVE
        results = [(call, _run_tool(session, server, gate, step, call, done)) for call in calls]
        session.history.append(llm.tool_results(results))


def _run_tool(session, server, gate, step, call, done) -> str:
    """One tool call: gate, send, shorten, trace. Errors come back as text, so the model can react to them."""
    name, arguments, t0 = call.name, dict(call.args or {}), time.monotonic()
    refusal = gate.refusal(name, arguments)
    if refusal:
        session.trace.write("gate_block", step=step, tool=name, args=arguments, reason=refusal, ms=_ms(t0))
        return refusal
    arguments = gate.with_user(name, arguments)
    try:
        text, is_error = server.call(name, arguments)
    except Exception as exc:
        text, is_error = f"The tool failed: {type(exc).__name__}: {exc}", True
    if gate.tools[name].destructive and not is_error:
        done.append(f"{name} {arguments}")
    if not gate.tools[name].read_only and not is_error:
        session.recorded = True
    text = ("ERROR: " if is_error else "") + safety.limit(text, config.MAX_RESULT_CHARS)
    session.trace.write("tool_call", step=step, tool=name, args=arguments, result=text, error=is_error, ms=_ms(t0))
    return text


def _shorten_old_results(history: list) -> None:
    """Tool results from earlier messages were already used. Keep only their beginning to save tokens."""
    for content in history:
        for part in content.parts or []:
            if part.function_response:
                text = str(part.function_response.response.get("result", ""))
                part.function_response.response = {"result": safety.limit(text, config.OLD_RESULT_CHARS)}


def _ms(since: float) -> int:
    return round((time.monotonic() - since) * 1000)
