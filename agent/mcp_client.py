"""Starts our MCP server as a child process and talks to it over stdio.

The MCP SDK is asynchronous, but respond() is an ordinary function. So the connection lives in one background
thread with its own event loop, and the methods below hand work to that thread and wait for the answer.
"""
import asyncio
import atexit
import os
import sys
import threading
from dataclasses import dataclass

from mcp import Client, StdioServerParameters

from agent.config import ROOT


@dataclass
class ToolInfo:
    name: str
    description: str
    schema: dict
    read_only: bool
    destructive: bool


class OpsServer:
    def __init__(self):
        self._loop = None
        self._client = None
        self._stop = None
        self._error = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=lambda: asyncio.run(self._serve()), daemon=True)
        self._thread.start()
        self._ready.wait(60)
        if self._client is None:
            raise RuntimeError(f"Could not start the MCP server: {self._error or 'timed out'}")
        atexit.register(self.close)

    async def _serve(self):
        """Open the connection, keep it open until close(), then shut down in the same task that opened it."""
        # The SDK passes only a few variables to the server, so we add the ones backend.py reads.
        env = {k: v for k, v in os.environ.items() if k.startswith("VELDRA_")}
        env["PYTHONIOENCODING"] = "utf-8"
        params = StdioServerParameters(command=sys.executable, args=["-m", "server"], cwd=str(ROOT), env=env)
        self._loop, self._stop = asyncio.get_running_loop(), asyncio.Event()
        try:
            async with Client(params, read_timeout_seconds=60) as client:
                self._client = client
                self._ready.set()
                await self._stop.wait()
        except Exception as exc:
            self._error = exc
        finally:
            self._ready.set()

    def _run(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(timeout=90)

    def close(self):
        if self._thread.is_alive():
            self._loop.call_soon_threadsafe(self._stop.set)
            self._thread.join(10)

    def tools(self) -> list[ToolInfo]:
        found = []
        for t in self._run(self._client.list_tools()).tools:
            a = t.annotations
            read_only = bool(a and a.read_only_hint)
            # The MCP default: a tool that doesn't say otherwise must be treated as destructive.
            destructive = not read_only and not (a and a.destructive_hint is False)
            found.append(ToolInfo(t.name, t.description or "", t.input_schema, read_only, destructive))
        return found

    def call(self, name: str, arguments: dict) -> tuple[str, bool]:
        """Returns (text, is_error)."""
        result = self._run(self._client.call_tool(name, arguments))
        text = "\n".join(part.text for part in result.content if part.type == "text")
        return text, bool(result.is_error)

    def documents(self) -> dict[str, str]:
        """Every resource the server offers: the policies and the runbooks."""
        uris = [str(r.uri) for r in self._run(self._client.list_resources()).resources]
        return {uri: self._run(self._client.read_resource(uri)).contents[0].text for uri in uris}

    def prompt(self, name: str, arguments: dict) -> str:
        messages = self._run(self._client.get_prompt(name, arguments)).messages
        return "\n".join(m.content.text for m in messages)
