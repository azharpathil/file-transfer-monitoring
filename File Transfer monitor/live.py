"""Live monitoring: checks again and again, updates output/status.html and sends one alert per problem.

  python live.py            check every 5 minutes (time is in config.json)
  python live.py --once     one check, for Windows Task Scheduler
  add --no-ai to skip Ollama
Stop with Ctrl+C.
"""
import argparse, json, os, socket, sys, time, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from checker import PROBLEMS, check_day
from experience import NEED, compare, load, remember
from expected import expand
from explain import explain, problem_key
from page import LABEL, TRAFFIC, render
from sources import read_all
from traffic import check_traffic


def write(path, text):
    """Replace the file in one step, so a browser never sees half a page."""
    tmp = Path(str(path) + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    for i in range(10):
        try:
            return os.replace(tmp, path)
        except PermissionError:  # Windows: the browser may be reading it at this moment
            time.sleep(.2)
    raise PermissionError(f"Could not update {path}")


def load_config(path="config.json"):
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    cfg["files"] = expand(cfg["files"])
    return cfg


def load_state(path, day):
    try:
        s = json.loads(path.read_text(encoding="utf-8"))
        if s["day"] == str(day):
            return s
    except (OSError, ValueError, KeyError):
        pass
    return {"day": str(day), "open": {}, "ai": {}, "alerts": []}


def find_changes(state, rep):
    """Compare with the last check. Returns [(id, new key or None if solved, alert text)]."""
    out = []
    broken = [n for n, ok in (("S3", rep["s3_ok"]), ("Elastic logs", rep["logs_ok"])) if not ok]
    was = state["open"].get("_system")
    if broken and was != broken:
        out.append(("_system", broken, f"MONITORING PROBLEM: {' and '.join(broken)} not available or out of date. File statuses may be unknown."))
    elif was and not broken:
        out.append(("_system", None, "SOLVED: S3 and Elastic logs are available again."))
    groups = {g["id"]: g for g in rep.get("groups", [])}
    for gid, g in groups.items():
        if gid not in state["open"]:  # one alert for the group, not one per file
            out.append((gid, [g["status"], g["name"]], f"{LABEL[g['status']].upper()} TOGETHER: {g['count']} {g['name']} files at {g['stage']}, one common cause. {g['reason']} Next step: {g['next_step']}"))
    for gid in [k for k in state["open"] if k.startswith("group:") and k not in groups]:
        # Do not call it solved while S3 or the logs cannot be read.
        if not broken:
            out.append((gid, None, f"SOLVED: {state['open'][gid][1]} files no longer fail together."))
    for f in rep["files"]:
        if f.get("group"):
            continue
        key, old = problem_key(f), state["open"].get(f["id"])
        # Unknown files are covered by the single system alert. Waiting means a retry is still running.
        if f["status"] in ("missing", "failed", "late") and key != old:
            out.append((f["id"], key, f"{LABEL[f['status']].upper()}: {f['file']} ({f['source']} to {f['destination']}) at {f['stage']}. {f['reason']} Next step: {f['next_step']}"))
        elif f["status"] == "on_time" and old:
            out.append((f["id"], None, f"SOLVED: {f['file']} " + (f"reached {f['destination']} on time after a retry." if f["stages"]["push"]["state"] == "ok" else "was fetched on time after a retry.")))
    for t in rep.get("traffic", []):
        fid = "traffic:" + t["id"]
        old = state["open"].get(fid)
        if t["state"] == "ok" and old:
            out.append((fid, None, f"SOLVED: {t['name']} traffic is back to normal."))
        elif t["state"] not in ("ok", "unknown", old):
            out.append((fid, t["state"], f"TRAFFIC {TRAFFIC[t['state']].upper()}: {t['name']}. {t['text']} Next step: {t['next_step']}"))
    return out


def send(url, text):
    if not url:
        return
    req = urllib.request.Request(url, json.dumps({"text": text}).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=15):
        pass


def problems(rep):
    return sorted([f["id"], *problem_key(f)] for f in rep["files"] if f["status"] in PROBLEMS)


def check(cfg, day, now, use_ai, folder, live_note, every, texts=None, past=None, refresh=None, settle=0):
    """texts: AI answers written meanwhile by another thread. past: arrivals of earlier days, read from the logs.
    settle: when the problems change, look again after so many seconds until two looks agree. S3 and Elastic are read
    one after the other, so a file that changes in between can look wrong for a moment."""
    folder.mkdir(exist_ok=True)
    state_file = folder / "state.json"
    state = load_state(state_file, day)
    state["ai"].update(texts or {})
    asked, began, tries = now, time.monotonic(), 4

    def look():
        s3, logs, errors = read_all(cfg, day)
        # The time after reading: a file saved while we were reading is in the list, so it must count
        now = asked + timedelta(seconds=time.monotonic() - began)
        return now, logs, errors, check_day(cfg, day, now, s3, logs)
    now, logs, errors, rep = look()
    while settle and tries and problems(rep) != state.get("problems"):
        state["problems"], tries = problems(rep), tries - 1
        time.sleep(settle)
        now, logs, errors, rep = look()
    # Files that still look different at every look get no alert now; the next check looks at them again
    changing = {p[0] for a, b in ((problems(rep), state["problems"]), (state["problems"], problems(rep))) for p in a if p not in b} if settle else set()
    state["problems"] = problems(rep)
    for x in errors:
        print("  Could not read " + x, file=sys.stderr)
    if cfg.get("traffic"):
        rep["traffic"] = check_traffic(cfg, now, logs, rep["logs_ok"])
    memory = load(folder / "experience.json")  # survives restarts and new days
    for source, days in (past or {}).items():
        for d, seen in days.items():
            memory.setdefault(source, {})[d] = seen  # the logs are the proof, also after the list of expected files changed
    remember(memory, rep, day, now)
    write(folder / "experience.json", json.dumps(memory))
    rep["experience"] = compare(memory, day, now, cfg.get("learn_days", NEED))
    explain(cfg, rep, PROBLEMS, use_ai, state["ai"])
    for fid, key, text in find_changes(state, rep):
        if fid in changing:
            continue
        print(f"  {now:%H:%M}  {text}")
        try:
            send(cfg["live"]["webhook_url"], text)
        except OSError as e:  # not marked as sent, so the next check tries again
            print(f"  Alert not delivered, will retry: {e}", file=sys.stderr)
            continue
        if key is None:
            state["open"].pop(fid, None)
        else:
            state["open"][fid] = key
        state["alerts"] = (state["alerts"] + [{"time": f"{now:%H:%M}", "text": text}])[-50:]
        with open(folder / "alerts.log", "a", encoding="utf-8") as f:
            f.write(f"{now:%Y-%m-%d %H:%M} {text}\n")
    write(state_file, json.dumps(state, indent=1))
    write(folder / "report.json", json.dumps(rep))
    live = {"generated": time.time(), "stale_after": max(every * 3, 60), "note": live_note, "alerts": state["alerts"]}
    write(folder / "status.html", render(rep, sample=cfg.get("sample", False), refresh=refresh or min(max(every, 2), 30), live=live))
    n = sum(f["status"] in PROBLEMS for f in rep["files"])
    rep["ai"] = state["ai"]
    if refresh is None:  # the web server checks every few seconds, so it does not print each time
        print(f"{now:%H:%M} checked {len(rep['files'])} files, {n} with problems" + (f"  (AI not available: {rep['ai_error']})" if rep["ai_error"] else ""))
    return rep


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--once", action="store_true")
    a.add_argument("--no-ai", action="store_true")
    a.add_argument("--config", default="config.json")
    a = a.parse_args()
    os.chdir(Path(__file__).resolve().parent)  # Task Scheduler starts in another folder
    cfg = load_config(a.config)
    tz = timezone(timedelta(hours=cfg["utc_offset_hours"]))
    lock = socket.socket()  # only one monitor at a time, or alerts would be sent twice
    try:
        lock.bind(("127.0.0.1", 47653))
    except OSError:
        sys.exit("Another monitor is already running.")
    every = cfg["live"]["check_every_sec"]
    print(f"Live monitoring, every {every} seconds. Open output/status.html in a browser. Ctrl+C stops it.")
    while True:
        began = time.monotonic()
        now = datetime.now(tz)
        try:
            check(cfg, now.date(), now, not a.no_ai, Path("output"), "", every)
        except Exception as e:  # keep monitoring; the page warns if checks keep failing
            print(f"{now:%H:%M} CHECK FAILED: {type(e).__name__}: {e}", file=sys.stderr)
            if a.once:
                sys.exit(1)
        if a.once:
            return
        time.sleep(max(1, every - (time.monotonic() - began)))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Stopped.")
