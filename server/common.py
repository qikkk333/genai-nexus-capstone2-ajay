"""Small helpers shared by the tool files."""
import functools
import json

from mcp.server.mcpserver.exceptions import ToolError

import backend
from server.policy import PolicyError


def as_text(data) -> str:
    """Compact JSON: the same facts for fewer tokens than indented JSON."""
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def safe_tool(fn):
    """Turn backend and policy errors into tool errors, so the model reads the reason and can react."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return as_text(fn(*args, **kwargs))
        except (backend.BackendError, PolicyError) as exc:
            raise ToolError(str(exc)) from exc
    return wrapper
