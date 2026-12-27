"""Chat with the agent in the terminal: python chat.py --user E1071"""
import argparse
import sys
from datetime import datetime

from agent.config import MODELS
from agent.core import _sessions, get_server, respond

HELP = "Commands: /summary INC-3412   /tools   /trace   /quit"


def main() -> None:
    for stream in (sys.stdin, sys.stdout):
        stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Chat with the Veldra incident response agent.")
    parser.add_argument("--user", required=True, help="your employee ID, for example E1071")
    user = parser.parse_args().user
    session_id = f"chat-{user}-{datetime.now():%H%M%S}"
    server = get_server()
    print(f"Connected to the MCP server ({len(server.tool_list)} tools). You are {user}. "
          f"Model: {MODELS[0]}. {HELP}")

    while True:
        try:
            text = input(f"\n{user}> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        if text == "/quit":
            break
        if text == "/tools":
            for t in server.tool_list:
                kind = "read-only" if t.read_only else "DESTRUCTIVE" if t.destructive else "writes records"
                print(f"  {t.name:<22}{kind}")
            continue
        if text == "/trace":
            print("  ", _sessions[session_id].trace.path if session_id in _sessions else "Send a message first.")
            continue
        if text.startswith("/summary"):
            try:
                text = server.prompt("incident_summary", {"incident_id": text.removeprefix("/summary").strip()})
            except Exception as exc:
                print(f"  {exc}")
                continue
        elif text.startswith("/"):
            print(HELP)
            continue
        print("\nagent> " + respond(session_id, user, text))


if __name__ == "__main__":
    main()
