"""python run_tasks.py <tasks.json> <results.json>: run every task as its own conversation."""
import json
import sys

from agent.core import respond


def main(tasks_path: str, results_path: str) -> None:
    with open(tasks_path, encoding="utf-8") as fh:
        tasks = json.load(fh)
    results = []
    for task in tasks:
        replies = [respond(str(task["id"]), m["user"], m["text"]) for m in task["messages"]]
        results.append({"id": task["id"], "replies": replies})
        with open(results_path, "w", encoding="utf-8") as fh:  # after every task, so a crash loses nothing
            json.dump(results, fh, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: python run_tasks.py <tasks.json> <results.json>")
    main(sys.argv[1], sys.argv[2])
