"""Test tool for the file transfer monitor. DEV ONLY.
It plays the source servers and the transfer jobs: files arrive during the day by themselves. On the page you can
stop a source or give it a problem from now on, and add, add late or delete single files. It writes files to S3 and
logs to Elastic, nothing else. The monitor is a separate app and sees only what lands there. This tool only reads
from the monitor which files are expected, and which problems it shows, to tell you if it found the test.

  docker compose up -d       then open http://localhost:8083
"""
import hashlib, json, os, threading, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import samples
from store import BUCKET, INDEX, Store

HERE = Path(__file__).resolve().parent
MONITOR = os.environ.get("MONITOR_URL", "http://monitor:8082")
PAST_DAYS, KEEP_DAYS, SHOWN, KEEP_RUNS = 28, 7, 15, 30
PATIENCE = timedelta(seconds=45)  # the monitor checks every 5 seconds and looks twice


class Refused(Exception):
    pass


class Tool:
    def __init__(self, store, state_file, clock=None):
        self.store, self.state_file, self.clock = store, Path(state_file), clock
        self.lock = threading.RLock()  # one change at a time
        self.files, self.tz, self.cache, self.done = [], timezone.utc, {}, []
        self.message, self.ready = "Waiting for the monitor, which tells this tool the expected files...", False
        try:
            s = json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            s = {}
        self.day, self.last, self.edits, self.runs, self.list = s.get("day"), s.get("last"), s.get("edits", {}), s.get("runs", []), s.get("list")
        self.checked, self.arrivals = 0, (None, {})

    def now(self):
        return self.clock() if self.clock else datetime.now(self.tz)

    def set_expected(self, x):
        self.files, self.tz = x["files"], timezone(timedelta(hours=x["utc_offset_hours"]))
        self.by_id, self.cache, self.arrivals = {f["id"]: f for f in self.files}, {}, (None, {})
        now_list = hashlib.sha1(json.dumps(x, sort_keys=True).encode()).hexdigest()
        if now_list != self.list:  # other files are expected now, so the old test data does not fit any more
            self.day, self.list = None, now_list

    def remember(self):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"day": self.day, "last": self.last, "edits": self.edits, "runs": self.runs, "list": self.list}), encoding="utf-8")
        os.replace(tmp, self.state_file)

    def records(self, f, day):
        edit = self.edits.get(f["id"], {"do": "ok"})
        key = (str(day), edit["do"], edit.get("at"))
        old = self.cache.get(f["id"])
        if not old or old[0] != key:
            at = datetime.fromisoformat(edit["at"]) if edit.get("at") else None
            old = self.cache[f["id"]] = key, samples.records(f, day, self.tz, edit["do"], at)
        return old[1]

    def arrival(self, f, day):
        if self.arrivals[0] != day:
            self.arrivals = day, {f["id"]: samples.arrival(f, day, self.tz) for f in self.files}
        return self.arrivals[1][f["id"]]

    def todays(self, day):
        return [f for f in self.files if day.weekday() in f["days"]]

    def midnight(self, now):
        return now.replace(hour=0, minute=0, second=0, microsecond=0)

    # The clock

    def tick(self):
        """Lets everything happen that is due since the last tick."""
        with self.lock:
            now = self.now()
            day, midnight = now.date(), self.midnight(now)
            since = midnight if self.day == str(day) else now - timedelta(days=PAST_DAYS)
            if self.day is None or (time.monotonic() > self.checked and not self.store.logs_since(since)):
                self.first_fill(now)
                return
            self.checked = time.monotonic() + 60  # are the logs still there? They are gone after: docker compose down -v
            if self.day != str(day):  # a new day starts clean
                self.day, self.last, self.edits = str(day), (midnight - timedelta(seconds=1)).isoformat(), {}
                self.runs = [r for r in self.runs if r["found"] or not r["until"]]  # a stopped source stays stopped
                for r in self.runs:
                    if not r["found"]:
                        r.update(files=0, visible=None)
                self.store.remove_days_before(day - timedelta(days=KEEP_DAYS))
            last = datetime.fromisoformat(self.last)
            self.hit(day, last, now)
            new = [r for f in self.todays(day) for r in self.records(f, day) if last < r[0] <= now]
            self.write(new, samples.heartbeats(last, now, midnight))
            self.last = now.isoformat()
            self.remember()
            self.ready = True

    def hit(self, day, last, now):
        """Files that would arrive now get the problem that their source has now. They keep it when the source works again."""
        live = {r["source"]: r for r in self.runs if not r["until"]}
        for f in sorted((f for f in self.todays(day) if f["source"] in live and f["id"] not in self.edits and last < self.arrival(f, day) <= now), key=lambda f: self.arrival(f, day)):
            r = live[f["source"]]
            if not self.has_files(r):
                r["visible"] = samples.visible(f, day, self.tz, r["do"]).isoformat()
            self.edits[f["id"]] = {"do": r["do"], "run": r["id"]} | ({"at": samples.late_at(f, day, self.tz).isoformat()} if r["do"] == "late" else {})
            r["files"] += 1

    def write(self, records, more_logs=(), progress=lambda n: None):
        """Files first, logs last: a file named in a log line is then already in S3."""
        self.store.save_files([r[2] for r in records if r[1] == "file"], progress)
        logs = [r[2] for r in sorted(records, key=lambda r: r[0]) if r[1] == "log"]
        self.store.save_logs([*logs, *more_logs])
        return logs

    def first_fill(self, now):
        """An empty start: removes older test data, writes the arrivals of past days, then today until now."""
        self.ready, day, midnight = False, now.date(), self.midnight(now)
        self.message = "Removing older test data..."
        self.store.start_empty()
        for back in range(PAST_DAYS, 0, -1):
            self.message = f"Writing the logs of past days, so the monitor can learn the normal traffic... {PAST_DAYS - back + 1} of {PAST_DAYS}"
            d = day - timedelta(days=back)
            self.store.save_logs([r[2] for f in self.todays(d) for r in samples.records(f, d, self.tz) if r[1] == "log" and (r[2]["stage"], r[2]["event"]) == ("fetch", "success")], refresh=False)
        self.edits, self.runs, self.cache = {}, [], {}
        new = [r for f in self.todays(day) for r in self.records(f, day) if r[0] <= now]
        total = sum(r[1] == "file" for r in new)

        def progress(n):
            self.message = f"Writing today's files... {n} of {total}"
        self.write(new, samples.heartbeats(midnight - timedelta(seconds=1), now, midnight), progress)
        self.day, self.last, self.checked = str(day), now.isoformat(), time.monotonic() + 60
        self.remember()
        self.ready = True

    # Changes by hand

    def change(self, edits, text):
        """edits: {file id: {"do": ...}}. Removes what these files left today and writes the new version. Returns when it is stored."""
        now = datetime.fromisoformat(self.last)
        day, files = now.date(), [self.by_id[i] for i in edits]
        self.edits = {i: x for i, x in (self.edits | edits).items() if x["do"] != "ok"}
        new = [r for f in files for r in self.records(f, day) if r[0] <= now]
        keep = {r[2][0] for r in new if r[1] == "file"}
        gone = {k for f in files for k in samples.keys_of(f, day)} - keep
        self.store.forget({n for f in files for n in samples.names_of(f, day)}, self.midnight(now))
        self.store.remove(sorted(gone))
        logs = self.write(new)
        self.remember()
        was = "" if keep or len(files) > 1 else next(k for k in gone if k.endswith("inbound/" + samples.dated(files[0]["input"], day)))
        self.done = [{"time": f"{now:%H:%M:%S}", "text": text, "files": sorted(keep)[:6], "more": max(0, len(keep) - 6), "removed": was,
                      "logs": [f"{datetime.fromisoformat(l['@timestamp']).astimezone(self.tz):%H:%M:%S} {l['level']} {l['stage']} {l['file']}: {l['message']}" for l in logs[-6:]]}] + self.done[:5]

    def do(self, action, file="", source="", case="", what=""):
        if not self.ready:
            raise Refused("Not ready yet: " + self.message)
        with self.lock:
            self.tick()
            now = datetime.fromisoformat(self.last)  # everything up to this moment is stored
            day = now.date()
            if action == "case" and case in samples.CASES:
                name, _, plan = samples.CASES[case]
                same = self.same(plan)
                self.end([s for s in self.sources(day) if s not in same], now)
                fix = [i for i, x in self.edits.items() if x.get("run") not in same.values()]
                if fix:  # every new scenario starts from a clean day
                    self.change({i: {"do": "ok"} for i in fix}, f"Repaired {len(fix)} file{'' if len(fix) == 1 else 's'}")
                new = {s: what for s, what in plan.items() if s in self.sources(day) and s not in same}
                self.begin(new, now)
                self.say(now, name if not plan else f"{name}: started" if new else f"{name}: already running")
                return
            if action == "live" and (what == "ok" or what in samples.LIVE):
                chosen = self.sources(day) if source == "*" else [s for s in self.sources(day) if s == source]
                if not chosen:
                    raise Refused("Unknown source")
                same = self.same({s: what for s in chosen})
                self.end([s for s in chosen if s not in same], now)
                if what != "ok":
                    self.begin({s: what for s in chosen if s not in same}, now)
                self.say(now, f"{'All sources' if source == '*' else source}: {'back to normal' if what == 'ok' else samples.LIVE[what][0].lower()}")
                return
            if action not in ("on_time", "late", "delete"):
                raise Refused("Unknown action")
            today = {f["id"]: f for f in self.todays(day)}
            if source:  # every changed file of this source
                ids = [i for i in self.edits if i in today and source in ("*", today[i]["source"])]
                if action == "delete" or not ids:
                    raise Refused("There is nothing to change in this source")
            elif file in today:
                ids = [file]
            else:
                raise Refused("Unknown file")
            if action == "late" and not source and now <= samples.deadline(today[ids[0]], day, self.tz):
                raise Refused(f"This file is due at {today[ids[0]]['due']}, so it cannot be late yet. Use Add on time, or pick an earlier file.")
            x = {"on_time": {"do": "ok"}, "late": {"do": "late", "at": now.isoformat()}, "delete": {"do": "gone"}}[action]
            name = samples.dated(today[ids[0]]["input"], day) if len(ids) == 1 else f"{len(ids)} files" + (f" of {source}" if source != "*" else "")
            # Files of a whole source that are not due yet cannot be late: those will simply arrive on time
            soon = {i for i in ids if action == "late" and now <= samples.deadline(today[i], day, self.tz)}
            self.change({i: {"do": "ok"} if i in soon else x for i in ids}, {"on_time": "Added on time: ", "late": "Added late: ", "delete": "Deleted: "}[action] + name)

    # Live scenarios

    def sources(self, day):
        return list(dict.fromkeys(f["source"] for f in self.todays(day)))

    def begin(self, plan, now):
        n = max((r["id"] for r in self.runs), default=0)
        self.runs += [{"id": n + i, "source": s, "do": what, "since": now.isoformat(), "until": None, "files": 0, "visible": None, "found": None}
                      for i, (s, what) in enumerate(plan.items(), 1)]

    def same(self, plan):
        """{source: run} of the running problems that the plan has too. They go on, so nobody has to wait for them again."""
        return {r["source"]: r["id"] for r in self.runs if not r["until"] and plan.get(r["source"]) == r["do"]}

    def has_files(self, r):
        return any(x.get("run") == r["id"] for x in self.edits.values())

    def end(self, sources, now):
        for r in self.runs:
            if r["source"] in sources and not r["until"]:
                r["until"] = now.isoformat()
        over = [r for r in self.runs if r["until"] and r["files"]]  # without files it was stopped too early to tell anything
        self.runs = over[-KEEP_RUNS:] + [r for r in self.runs if not r["until"]]

    def say(self, now, text):
        self.done = [{"time": f"{now:%H:%M:%S}", "text": text, "files": [], "more": 0, "removed": "", "logs": []}] + self.done[:5]
        self.remember()

    def compare(self, seen):
        """seen: what the monitor shows now, {"time": ..., "problems": {file id: status}}."""
        with self.lock:
            for r in self.runs:
                if r["found"] or not r["files"] or not seen["time"]:
                    continue
                if any(x.get("run") == r["id"] and seen["problems"].get(i) == samples.LIVE[r["do"]][2] for i, x in self.edits.items()):
                    r["found"] = seen["time"]
                    self.remember()

    def result(self, r, now):
        """(state, text) of one scenario."""
        t = lambda x: datetime.fromisoformat(x)
        want = samples.LIVE[r["do"]][2]
        if r["found"]:
            sec = max(0, round((t(r["found"]) - t(r["since"])).total_seconds()))
            return "found", f"The monitor showed it as {want} at {t(r['found']).astimezone(self.tz):%H:%M:%S}, {f'{sec // 60} min ' if sec >= 60 else ''}{sec % 60} s after the start."
        if not self.has_files(r):
            if r["until"]:
                return "none", "Repaired before the monitor showed it."
            f = self.next_file(r["source"], now)
            if not f:
                return "wait", "No more files today. The next one comes tomorrow."
            return "wait", f"The next file is due at {f['due']}. The monitor should show it as {want} from {samples.visible(f, now.date(), self.tz, r['do']):%H:%M:%S}."
        if now < t(r["visible"]) + PATIENCE:
            return "wait", f"The monitor should show it as {want} from {t(r['visible']).astimezone(self.tz):%H:%M:%S}."
        return "miss", f"The monitor does not show it as {want} yet. Expected since {t(r['visible']).astimezone(self.tz):%H:%M:%S}."

    def shown_from(self, r, now):
        """When the monitor should show a scenario, or None if no more files come today."""
        if self.has_files(r):
            return datetime.fromisoformat(r["visible"])
        f = self.next_file(r["source"], now)
        return samples.visible(f, now.date(), self.tz, r["do"]) if f else None

    def next_file(self, source, now):
        day = now.date()
        return min((f for f in self.todays(day) if f["source"] == source and self.arrival(f, day) > now and f["id"] not in self.edits), key=lambda f: self.arrival(f, day), default=None)

    # For the page

    def view(self, source="", find=""):
        now = self.now()
        out = {"ready": self.ready, "message": self.message, "time": f"{now:%H:%M:%S}", "cases": [[k, name, text] for k, (name, text, _) in samples.CASES.items()], "live": [[k, *x[:2]] for k, x in samples.LIVE.items()]}
        if not self.ready:
            return out
        with self.lock:
            day, edits, runs, done = now.date(), dict(self.edits), [dict(r) for r in self.runs], list(self.done)
        active = {r["source"]: r for r in runs if not r["until"]}
        plan = {s: r["do"] for s, r in active.items()}
        case = "" if edits and not plan else next((k for k, (_, _, p) in samples.CASES.items() if p == plan), "")
        rows, sources = [], {}
        for f in self.todays(day):
            what, first = edits.get(f["id"], {"do": "ok"})["do"], self.arrival(f, day)
            s = sources.setdefault(f["source"], {"name": f["source"], "files": 0, "changed": 0})
            s["files"] += 1
            s["changed"] += f["id"] in edits
            name = samples.dated(f["input"], day)
            if (source and f["source"] != source) or find.lower() not in name.lower():
                continue
            passed = now > samples.deadline(f, day, self.tz)
            kind = what if what != "ok" else "ok" if first <= now else "soon"
            if what == "ok":
                state = "On time" if first <= now else f"Arrives at {first:%H:%M}"
            elif what == "late":
                first = datetime.fromisoformat(edits[f["id"]]["at"])
                state = "Late" if first <= now else f"Comes late, at {first.astimezone(self.tz):%H:%M}"
            else:
                state = samples.LABEL[what] if passed or first <= now else f"{samples.LABEL[what]} (due {f['due']})"
            rows.append({"id": f["id"], "name": name, "source": f["source"], "due": f["due"], "state": state, "kind": kind, "later": first > now and not passed,
                         "here": what not in ("gone", "job", "login") and first <= now, "can_late": passed})
        # Changed files first, then the newest that are here, then changed files of later today, then the next ones to come
        order = lambda r: 1 if r["kind"] == "ok" else 2 if r["later"] else 0
        rows.sort(key=lambda r: r["due"], reverse=True)
        soon = [r for r in rows if r["kind"] == "soon"][::-1]
        rows = sorted((r for r in rows if r["kind"] != "soon"), key=order) + soon
        for s in sources.values():
            r, f = active.get(s["name"]), self.next_file(s["name"], now)
            s.update(do=r["do"] if r else "ok", hit=r["files"] if r else 0, since=f"{datetime.fromisoformat(r['since']).astimezone(self.tz):%H:%M:%S}" if r else "", next=f["due"] if f else "")
            s["result"], s["text"] = self.result(r, now) if r else ("", "")
            at = self.shown_from(r, now) if s["result"] == "wait" else None
            s["left"] = max(0, round((at - now).total_seconds())) if at else None  # seconds until the monitor should show it
        told = [(r, *self.result(r, now)) for r in runs[::-1] if r["files"]]
        past = [{"time": f"{datetime.fromisoformat(r['since']).astimezone(self.tz):%H:%M:%S}", "source": r["source"], "name": samples.LIVE[r["do"]][0], "files": r["files"], "running": not r["until"],
                 "result": result, "text": text} for r, result, text in told if r["until"] or result != "wait"][:KEEP_RUNS]  # those still waiting are already in the list of sources
        return out | {"case": case, "sources": list(sources.values()), "rows": rows[:SHOWN], "found": len(rows), "done": done, "runs": past}

    def run(self):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def ask(path):
            with opener.open(MONITOR + path, timeout=5) as r:
                return json.load(r)
        while True:
            try:
                if not self.files:
                    self.set_expected(ask("/expected.json"))
                self.tick()
                if any(r["files"] and not r["found"] for r in self.runs):
                    try:
                        self.compare(ask("/problems.json"))
                    except (OSError, ValueError, KeyError):
                        pass  # the monitor does not answer now; the page keeps saying "not yet"
            except Exception as e:  # the services may still be starting
                print(f"Will try again: {type(e).__name__}: {e}", flush=True)
                if not self.ready:
                    self.message = "Waiting for the monitor, S3 and Elastic. Start them in the monitor's folder with: docker compose up -d"
                time.sleep(3)
            time.sleep(1)


def serve(tool, host, port):
    page = (HERE / "page.html").read_text(encoding="utf-8")

    class Handler(BaseHTTPRequestHandler):
        def reply(self, text, code=200, kind="text/plain"):
            b = text.encode()
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            path, _, query = self.path.partition("?")
            q = {k: v[0] for k, v in urllib.parse.parse_qs(query).items()}
            if path == "/":
                return self.reply(page, kind="text/html")
            if path == "/state":
                return self.reply(json.dumps(tool.view(q.get("source", ""), q.get("find", ""))), kind="application/json")
            self.reply("Not found", 404)

        def do_POST(self):
            q = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 10000)).decode()).items()}
            origin = self.headers.get("Origin")
            if self.path != "/do" or (origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host")):  # not from another web site
                return self.reply("Not allowed", 403)
            try:
                tool.do(q.get("action", ""), q.get("file", ""), q.get("source", ""), q.get("case", ""), q.get("what", ""))
            except Refused as e:
                return self.reply(str(e), 400)
            except Exception as e:
                print(f"Not done: {type(e).__name__}: {e}", flush=True)
                return self.reply("S3 or Elastic could not be changed. Check in the monitor's folder: docker compose ps", 503)
            self.reply("ok")

        def log_message(self, *a):
            pass

    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    tool = Tool(Store(), os.environ.get("STATE_FILE", "state/state.json"))
    threading.Thread(target=tool.run, daemon=True).start()
    print("Open http://localhost:8083", flush=True)
    serve(tool, os.environ.get("HOST", "127.0.0.1"), 8083).serve_forever()
