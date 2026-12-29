"""Watches how files FLOW, not single files: too many, stopped, piling up, or sent twice.
Works from logs only, so file names may contain any time or number. Rules only, no AI.

Each feed in config "traffic" has its own normal:
  match        file name pattern, e.g. "CLICKS_*"
  max_per_min  more files than this in the last minute is a spike
  quiet_min    minutes without a file before the feed counts as stopped
  backlog_max  files sent to the processor but not processed yet
"""
from datetime import timedelta
from fnmatch import fnmatchcase
from checker import parse

BARS, DUPLICATE_MIN = 15, 3
NEXT = {"spike": "Ask {owner} if this is planned, and check that the processor keeps up.",
        "stopped": "Check that the fetch job is running, then ask {owner} if they stopped sending.",
        "backlog": "Check that the processor is running and not blocked.",
        "duplicates": "Ask {owner} why the same content is sent again, and check that customers do not get it twice."}


def check_traffic(cfg, now, logs, logs_ok):
    sent, finished = {}, set()
    for l in logs or []:
        if not l.get("file") or parse(l["@timestamp"]) > now:
            continue
        if l["stage"] == "fetch" and l["event"] == "published":
            sent.setdefault(l["file"], (parse(l["@timestamp"]), l.get("checksum")))
        elif l["stage"] == "process" and l["event"] in ("success", "error"):
            finished.add(l["file"])
    out = []
    for f in cfg["traffic"]:
        mine = {n: x for n, x in sent.items() if fnmatchcase(n, f["match"])}
        bars = [0] * BARS  # full minutes, oldest first; the last bar is the last 60 seconds
        for t, _ in mine.values():
            age = int((now - t).total_seconds() // 60)
            if age < BARS:
                bars[-1 - age] += 1
        last = max((t for t, _ in mine.values()), default=None)
        waiting = sum(n not in finished for n in mine)
        same = {}
        for n, (t, c) in mine.items():
            if c and now - t <= timedelta(minutes=DUPLICATE_MIN):
                same[c] = same.get(c, 0) + 1
        copies = sum(n - 1 for n in same.values())
        if not logs_ok:
            state, text = "unknown", "Logs are not up to date, so the traffic is not known."
        elif last is None or now - last > timedelta(minutes=f["quiet_min"]):
            state, text = "stopped", (f"No file since {last.astimezone(now.tzinfo):%H:%M}" if last else "No file today") + f"; normally at least one every {f['quiet_min']} min."
        elif bars[-1] > f["max_per_min"]:
            state, text = "spike", f"{bars[-1]} files in the last minute; normal is up to {f['max_per_min']}."
        elif waiting > f["backlog_max"]:
            state, text = "backlog", f"{waiting} files are waiting for the processor; normal is up to {f['backlog_max']}."
        elif copies:
            state, text = "duplicates", f"{copies} file(s) in the last {DUPLICATE_MIN} min have the same content as another file."
        else:
            state, text = "ok", f["about"] if f.get("about") else "Normal traffic."
        out.append({"id": f["id"], "name": f["name"], "state": state, "text": text, "next_step": NEXT.get(state, "").format(**f),
                    "bars": bars, "max_per_min": f["max_per_min"], "waiting": waiting, "total": len(mine)})
    return out
