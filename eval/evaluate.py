"""Score the agent on our own test set, and count what each run costs.

    python eval/evaluate.py                       our 10 tasks
    python eval/evaluate.py --only T03,T08        some of them
    python eval/evaluate.py --samples             the 10 sample tasks from the pack
    python eval/evaluate.py --plain               the "before" version of the experiment

The checking is done by the pack's own data/score.py, so our scores mean the same as the official ones. This script
adds model calls, tokens and tool calls per task, read from the traces.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def cost_of(trace: Path) -> dict:
    events = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    calls = [e for e in events if e["type"] == "llm_call"]
    return {"task": trace.name.split("_")[0], "llm_calls": len(calls),
            "tokens_in": sum(e["tokens"].get("in", 0) for e in calls),
            "tool_calls": sum(e["type"] == "tool_call" for e in events),
            "blocked": sum(e["type"] == "gate_block" for e in events),
            "crashed": any(e["type"] == "error" for e in events)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only")
    parser.add_argument("--samples", action="store_true")
    parser.add_argument("--plain", action="store_true")
    args = parser.parse_args()

    tasks = ROOT / ("data/tasks/sample_tasks.json" if args.samples else "eval/test_set.json")
    command = [sys.executable, str(ROOT / "data" / "score.py"), "--tasks", str(tasks)]
    if args.only:
        command += ["--only", args.only]
    env = dict(os.environ)
    if args.plain:
        env["VELDRA_PLAIN_TOOLS"] = "1"

    started = time.time()
    subprocess.run(command, cwd=ROOT, env=env, check=True)
    costs = [cost_of(p) for p in sorted((ROOT / "traces").glob("*.jsonl")) if p.stat().st_mtime >= started]
    print(f"\n{'task':<6}{'model calls':>12}{'tokens in':>12}{'tool calls':>12}{'blocked':>9}")
    for c in costs:
        print(f"{c['task']:<6}{c['llm_calls']:>12}{c['tokens_in']:>12,}{c['tool_calls']:>12}{c['blocked']:>9}"
              + ("   CRASHED" if c["crashed"] else ""))
    n = len(costs)
    print(f"{'mean':<6}{sum(c['llm_calls'] for c in costs) / n:>12.1f}{sum(c['tokens_in'] for c in costs) / n:>12,.0f}"
          f"{sum(c['tool_calls'] for c in costs) / n:>12.1f}{sum(c['blocked'] for c in costs) / n:>9.1f}")


if __name__ == "__main__":
    main()
