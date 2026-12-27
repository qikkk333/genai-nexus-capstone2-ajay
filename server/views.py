"""Shortens metrics and logs before they reach the model. Pure functions: data in, smaller data out."""
import re

MAX_LOG_GROUPS = 12
MAX_LINE_CHARS = 280


def hhmm(ts: str) -> str:
    return ts[11:16]


def abnormal_run(points: list, is_abnormal) -> list[str]:
    """The times of the latest run of at least 3 abnormal minutes in [[ts, value], ...], or [].

    Three in a row, so that a single noisy minute doesn't count as a problem.
    """
    runs, current = [], []
    for ts, value in points:
        if is_abnormal(value):
            current.append(ts)
        else:
            if len(current) >= 3:
                runs.append(current)
            current = []
    if len(current) >= 3:
        runs.append(current)
    return runs[-1] if runs else []


def abnormal_period(points: list, is_abnormal) -> dict | None:
    """When the latest problem started and ended, for the model to read."""
    run = abnormal_run(points, is_abnormal)
    if not run:
        return None
    started = hhmm(run[0]) if run[0] != points[0][0] else f"before {hhmm(run[0])}"
    return {"started": started, "ended": None if run[-1] == points[-1][0] else hhmm(run[-1])}


def normal_level(points: list, day_before) -> float:
    """What is normal here: the lower quarter of the window, or the day before if that is lower."""
    values = sorted(value for _, value in points)
    quarter = values[len(values) // 4]
    return quarter if day_before is None else min(quarter, day_before)


def slow_limit(points: list, day_before) -> float:
    """Latency above this is abnormal: 40% over the normal level."""
    return 1.4 * normal_level(points, day_before)


def error_limit(points: list, day_before) -> float:
    """An error rate above this is abnormal: half a percentage point over the normal level."""
    return normal_level(points, day_before) + 0.5


def group_logs(lines: list[dict]) -> list[dict]:
    """Merge lines that differ only in their numbers into one entry with a count. Input is newest first."""
    groups = {}
    for line in lines:
        pattern = re.sub(r"\d+", "#", line["message"])
        key = (line["service"], line["level"], pattern)
        if key not in groups:
            groups[key] = {"service": line["service"], "level": line["level"], "count": 0, "first": "",
                           "last": hhmm(line["ts"]), "example": line["message"][:MAX_LINE_CHARS]}
        groups[key]["count"] += 1
        groups[key]["first"] = hhmm(line["ts"])  # newest first, so the last one we see is the oldest
    order = {"ERROR": 0, "WARN": 1, "INFO": 2}
    return sorted(groups.values(), key=lambda g: (order.get(g["level"], 3), -g["count"]))


def short_deployment(d: dict) -> dict:
    out = {"deploy_id": d["deploy_id"], "service": d["service"], "environment": d["environment"], "kind": d["kind"],
           "version": f"{d['previous_version']} -> {d['version']}", "started_at": d["started_at"],
           "finished_at": d["finished_at"], "is_live": d["is_live"], "author": (d["author"] or {}).get("name"),
           "summary": d["summary"]}
    if d["rolled_back_by"]:
        out["rolled_back_by"] = d["rolled_back_by"]
    return out
