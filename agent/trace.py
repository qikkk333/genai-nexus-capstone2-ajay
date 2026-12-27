"""Writes one JSON line per event to traces/<session>.jsonl."""
import json
import re
from datetime import datetime, timezone

from agent.config import TRACE_DIR


class Trace:
    def __init__(self, session_id: str):
        TRACE_DIR.mkdir(exist_ok=True)
        safe_name = re.sub(r"[^\w.-]", "_", session_id)
        started = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.path = TRACE_DIR / f"{safe_name}_{started}.jsonl"

    def write(self, event_type: str, **data) -> None:
        line = {"t": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "type": event_type, **data}
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
