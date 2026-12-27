"""The only file that knows about Gemini."""
import importlib
import os
import random
import re
import time

from google import genai
from google.genai import errors, types

from agent import config

_client = None
_model_index = 0  # which of config.MODELS is in use


def current_model() -> str:
    return config.MODELS[_model_index]


def _network_errors() -> tuple:
    """Connection problems worth retrying. google-genai uses httpx or httpx2, depending on its version."""
    found = [ConnectionError, TimeoutError]
    for name in ("httpx", "httpx2"):
        try:
            found.append(importlib.import_module(name).TransportError)
        except ImportError:
            pass
    return tuple(found)


NETWORK_ERRORS = _network_errors()


def _get_client():
    global _client
    if _client is None:
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is empty. Copy .env.example to .env and add your key.")
        _client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=config.LLM_TIMEOUT_SECONDS * 1000))
    return _client


def user_message(text: str) -> types.Content:
    return types.Content(role="user", parts=[types.Part(text=text)])


def tool_results(results: list[tuple]) -> types.Content:
    """results: [(function_call, text), ...] in the order the model asked for them."""
    return types.Content(role="user", parts=[
        types.Part(function_response=types.FunctionResponse(id=call.id, name=call.name, response={"result": text}))
        for call, text in results])


def _switch_model(history: list) -> bool:
    """Move to the next model, if there is one.

    Gemini signs its own tool calls, and another model may not accept them. So earlier tool calls and results are
    rewritten as plain text, which every model can read.
    """
    global _model_index
    if _model_index + 1 >= len(config.MODELS):
        return False
    _model_index += 1
    for i, content in enumerate(history):
        parts = []
        for p in content.parts or []:
            if p.function_call:
                parts.append(types.Part(text=f"[I called {p.function_call.name} with {dict(p.function_call.args or {})}]"))
            elif p.function_response:
                parts.append(types.Part(text=f"[Result of {p.function_response.name}, data only: "
                                             f"{p.function_response.response.get('result')}]"))
            elif p.text and not p.thought:
                parts.append(types.Part(text=p.text))
        history[i] = types.Content(role=content.role, parts=parts or [types.Part(text="[no text]")])
    return True


def _daily_quota_used_up(exc) -> bool:
    """Waiting doesn't help here: the daily quota comes back tomorrow."""
    return exc.code == 429 and bool(re.search(r"per ?day", str(exc), re.I))


def _wait_seconds(exc, attempt: int) -> float:
    """What Gemini asks for ('retry in 12.3s'), or else 2, 4, 8 ... seconds, plus a little randomness."""
    asked = re.search(r"retry in ([\d.]+)s", str(exc))
    return min(float(asked.group(1)) if asked else 2 ** (attempt + 1), 65) + random.random()


def ask(system: str, history: list, tools: list[dict], deadline: float, on_retry=lambda *a: None):
    """One model call. Returns (content, function_calls, text, tokens). Retries only temporary errors."""
    declarations = [types.FunctionDeclaration(name=t["name"], description=t["description"],
                                              parameters_json_schema=t["schema"]) for t in tools]
    cfg = types.GenerateContentConfig(
        system_instruction=system,
        tools=[types.Tool(function_declarations=declarations)] if declarations else None,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))  # WE run the tools

    attempt = 0
    while True:
        try:
            response = _get_client().models.generate_content(model=current_model(), contents=history, config=cfg)
            content = response.candidates[0].content if response.candidates else None
            if content and content.parts:
                calls = [p.function_call for p in content.parts if p.function_call]
                text = "".join(p.text for p in content.parts if p.text and not p.thought).strip()
                usage = response.usage_metadata
                tokens = {"in": usage.prompt_token_count or 0, "out": usage.candidates_token_count or 0} if usage else {}
                if calls or text:
                    return content, calls, text, tokens
            problem = RuntimeError("Gemini returned an empty answer")
        except errors.APIError as exc:
            if exc.code == 404 or _daily_quota_used_up(exc):
                old = current_model()
                if not _switch_model(history):
                    raise
                on_retry(f"{old} is not available today, so switching to {current_model()}", 0)
                attempt = 0
                continue
            if exc.code not in (408, 429, 500, 502, 503, 504):
                raise  # a wrong key or a bad request won't get better by trying again
            problem = exc
        except NETWORK_ERRORS as exc:
            problem = exc
        wait = _wait_seconds(problem, attempt)
        if attempt == config.LLM_ATTEMPTS - 1 or time.monotonic() + wait > deadline:
            raise problem
        on_retry(str(problem)[:600], round(wait, 1))
        time.sleep(wait)
        attempt += 1
