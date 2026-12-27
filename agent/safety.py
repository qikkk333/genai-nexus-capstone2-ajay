"""Gate 1: checks in the agent, before a tool call is sent. The server checks everything again (gate 2).

No company rule is written here. For a destructive tool we ask the server's read-only check_change_policy tool,
so both gates always give the same answer.
"""
import json
import re

from agent import config

USER_FIELD = "requested_by"

# "Don't change anything", "do not roll it back yet", "without making any changes". It must end in anything / any
# change / yet, so that "fix it without restarting checkout" does not hold back the right fix.
HOLD = re.compile(r"\b(don'?t|do not|without|not to)\s+(chang|touch|fix|do|mak|roll|restart|scal|appl|modify)\w*\s+"
                  r"(\w+\s+){0,3}?(anything|any\s+(\w+\s+)?changes?|yet)\b", re.I)


def schema_for_model(schema: dict) -> dict:
    """The tool's inputs without the user ID: the model must not see it or choose it."""
    shown = json.loads(json.dumps(schema))
    shown.get("properties", {}).pop(USER_FIELD, None)
    if USER_FIELD in shown.get("required", []):
        shown["required"].remove(USER_FIELD)
    return shown


class MessageGate:
    """Lives for one message. Knows who wrote it and what was already called."""

    def __init__(self, server, tools: list, user: str, message: str):
        self.server = server
        self.tools = {t.name: t for t in tools}
        self.user = user
        self.hold = bool(HOLD.search(message.replace("\u2019", "'")))
        self.seen = {}
        self.looked_at_production = False

    def with_user(self, name: str, arguments: dict) -> dict:
        """Put in the REAL user, replacing anything the model may have written there."""
        arguments = {k: v for k, v in arguments.items() if k != USER_FIELD}
        if USER_FIELD in self.tools[name].schema.get("properties", {}):
            arguments[USER_FIELD] = self.user
        return arguments

    def refusal(self, name: str, arguments: dict) -> str | None:
        """Why this call must not be sent, or None if it may go."""
        if name not in self.tools:
            return f"There is no tool named {name}."
        if name in ("get_health_overview", "query_metrics") and arguments.get("environment", "production") == "production":
            self.looked_at_production = True
        key = name + json.dumps(arguments, sort_keys=True, default=str)
        self.seen[key] = self.seen.get(key, 0) + 1
        if self.seen[key] > config.MAX_SAME_CALL:
            return "You already made this exact call. Use the earlier result, or finish with what you know."
        if not self.tools[name].destructive:
            return None
        if self.hold:
            return "BLOCKED: the user asked not to change anything in this message. Report what you found instead."
        return self._policy_refusal(name, arguments)

    def _policy_refusal(self, name: str, arguments: dict) -> str | None:
        wanted = self.tools["check_change_policy"].schema["properties"]
        question = {k: v for k, v in arguments.items() if k in wanted}
        text, is_error = self.server.call("check_change_policy",
                                          self.with_user("check_change_policy", {"action": name, **question}))
        if is_error:
            return f"BLOCKED: {text}"
        answer = json.loads(text)
        return None if answer["allowed"] else "BLOCKED, nothing was changed: " + " Also: ".join(answer["blocked_by"])


def limit(text: str, size: int) -> str:
    return text if len(text) <= size else text[:size] + f"... [cut: {len(text) - size} more characters]"
