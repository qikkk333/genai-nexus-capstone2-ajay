"""Every setting in one place."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")  # exactly this file, so a missing key is noticed and not picked up from another folder

# The first model is used until its free daily quota (500 requests) runs out or it stays unavailable; then the next one.
# To start with another one, put GEMINI_MODEL=<name> in .env. The models below then stay as its backups.
DEFAULT_MODELS = ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"]


def model_order(chosen: str | None) -> list[str]:
    """The chosen model first, then the others, each one only once."""
    return list(dict.fromkeys([chosen, *DEFAULT_MODELS] if chosen else DEFAULT_MODELS))


MODELS = model_order(os.getenv("GEMINI_MODEL"))
TRACE_DIR = ROOT / "traces"

MAX_STEPS = 20              # model calls per message
MAX_SECONDS = 280           # time per message (the scorer allows 900 s for a task of up to 3 messages)
MAX_SAME_CALL = 2           # the same tool with the same arguments, per message
MAX_RESULT_CHARS = 9000     # one tool result, as the model sees it
OLD_RESULT_CHARS = 1500     # tool results from earlier messages are cut to this
LLM_TIMEOUT_SECONDS = 60
LLM_ATTEMPTS = 6            # tries per model call when Gemini is busy or rate limited
