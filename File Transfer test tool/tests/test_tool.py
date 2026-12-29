"""Tests with a pretend S3 and Elastic. Run in this folder: python -m unittest discover -s tests"""
import json, tempfile, threading, unittest, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
import app, samples, store

TZ = timezone(timedelta(hours=4))
BASE = {"owner": "o", "destination": "d", "days": list(range(7)), "grace_min": 1, "min_kb": 5, "process_max_min": 5, "push_max_min": 5}
def feed(source, id, name, minutes):
    return [BASE | {"id": f"{id}_{m // 60:02}{m % 60:02}", "source": source, "input": f"{name}_{{date}}_{m // 60:02}{m % 60:02}.csv", "outputs": [f"{name}_{{date}}_{m // 60:02}{m % 60:02}.csv"], "due": f"{m // 60:02}:{m % 60:02}"} for m in minutes]
def daily(source, id, name, due):
    return BASE | {"id": id, "grace_min": 15, "process_max_min": 20, "push_max_min": 15, "source": source, "input": f"{name}_{{date}}.csv", "outputs": [f"{name}_{{date}}.out"], "due": due}
FILES = [daily("Payroll", "payroll", "PAY", "06:00"), daily("Bank", "fx_rates", "FX", "08:00"), daily("Warehouse", "stock", "STOCK", "07:30"),
         daily("Store sales", "store_sales", "SALES", "05:30") | {"outputs": ["A_{date}.csv", "B_{date}.csv"]},
         *feed("Suppliers", "catalog", "CATALOG", range(600, 620)), *feed("Bank", "txn", "TXN", range(0, 1440, 60)), *feed("Warehouse", "moves", "MOVES", range(0, 1440, 60)),
         *feed("Web orders", "orders", "ORDERS", range(0, 1440, 20)), *feed("Card payments", "cards", "CARDS", range(0, 1440, 30))]


class Fake:
    """Keeps files and logs in memory."""
    def __init__(self): self.files, self.logs, self.resets, self.fail = {}, {}, 0, False
    def start_empty(self): self.files.clear(); self.logs.clear(); self.resets += 1
    def logs_since(self, t): return sum(datetime.fromisoformat(l["@timestamp"]) >= t for l in self.logs.values())
    def remove(self, keys): [self.files.pop(k, None) for k in keys]
    def remove_days_before(self, day): self.remove([k for k in self.files if k.split("/")[1] < str(day)])
    def forget(self, names, since): self.logs = {k: l for k, l in self.logs.items() if not (l.get("file") in names and datetime.fromisoformat(l["@timestamp"]) >= since)}
    def save_files(self, files, progress=lambda n: None):
        if self.fail: raise OSError("S3 is down")
        self.files.update({k: size for k, _, size in files})
    def save_logs(self, logs, refresh=True): self.logs.update({json.dumps(l): l for l in logs})


class Tool(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.state, self.time = Path(t.name) / "s" / "state.json", datetime(2026, 12, 29, 15, 1, tzinfo=TZ)
        self.store = Fake()
        self.tool = self.start()

    def start(self):
        tool = app.Tool(self.store, self.state, lambda: self.time)
        tool.set_expected({"utc_offset_hours": 4, "files": FILES})
        tool.tick()
        return tool

    def later(self, **k):
        self.time += timedelta(**k); self.tool.tick()

    def logs(self, name, day="20261229"):
        return [(l["stage"], l["event"]) for l in sorted(self.store.logs.values(), key=lambda l: l["@timestamp"]) if l.get("file", "").startswith(f"{name}_{day}")]

    def has(self, part): return any(part in k for k in self.store.files)

    def test_first_start_fills_the_day_until_now(self):
        self.assertTrue(self.has("bank/2026-12-29/inbound/TXN_20261229_1400")); self.assertFalse(self.has("TXN_20261229_1600"))
        self.assertTrue(all(datetime.fromisoformat(l["@timestamp"]) <= self.time for l in self.store.logs.values()))
        old = {l["@timestamp"][:10] for l in self.store.logs.values() if l["stage"] == "fetch"}
        self.assertGreaterEqual(len(old), 28)
        self.assertFalse([k for k in self.store.files if "/2026-12-29/" not in k])

    def test_files_keep_arriving_by_themselves(self):
        self.later(hours=1)
        self.assertTrue(self.has("TXN_20261229_1600"))
        beats = [l for l in self.store.logs.values() if l["event"] == "heartbeat"]
        self.assertEqual(len(beats), 16 * 12 + 1)

    def test_delete_then_late_then_on_time(self):
        n = len(self.store.files)
        self.tool.do("delete", "payroll")
        self.assertFalse(self.has("PAY_")); self.assertEqual(self.logs("PAY"), [("fetch", "error")] * 3); self.assertEqual(len(self.store.files), n - 2)
        self.tool.do("late", "payroll")
        self.assertTrue(self.has("payroll/2026-12-29/inbound/PAY_20261229.csv")); self.assertEqual(self.logs("PAY"), [("fetch", "error")] * 3 + [("fetch", "success")])
        self.later(seconds=3); self.later(seconds=10)
        self.assertEqual(self.logs("PAY")[3:], [("fetch", "success"), ("process", "start"), ("process", "success"), ("push", "success")])
        self.assertIn(self.time.astimezone(timezone.utc).isoformat()[:15], next(l["@timestamp"] for l in self.store.logs.values() if l.get("file") == "PAY_20261229.csv" and l["stage"] == "fetch" and l["event"] == "success" and l["@timestamp"] > "2026-12-29"))
        self.tool.do("on_time", "payroll")
        self.assertEqual(self.logs("PAY")[0], ("fetch", "success")); self.assertEqual(len(self.store.files), n); self.assertEqual(self.tool.edits, {})
        self.assertEqual(self.logs("PAY", "20261228"), [("fetch", "success")])  # yesterday's log is not touched

    def test_only_a_due_file_can_be_late(self):
        with self.assertRaisesRegex(app.Refused, "cannot be late yet"):
            self.tool.do("late", "txn_1600")
        self.tool.do("delete", "txn_1600"); self.later(hours=2)
        self.assertFalse(self.has("TXN_20261229_1600")); self.assertEqual(len(self.logs("TXN_20261229_1600".split("_")[0], "20261229_1600")), 3)
        for bad in (dict(action="x", file="payroll"), dict(action="delete", file="nope"), dict(action="late", source="Payroll"), dict(action="delete", source="Bank"), dict(action="case", case="x"), dict(action="live", source="Bank", what="x"), dict(action="live", source="x", what="gone")):
            with self.assertRaises(app.Refused):
                self.tool.do(**bad)

    def problems(self):
        """What a perfect monitor would show now."""
        out, now, logs = {}, self.time, {}
        sizes = {k.split("/")[-1]: n for k, n in self.store.files.items() if "/inbound/" in k}
        for l in self.store.logs.values():
            logs.setdefault(l.get("file"), {})[l["stage"], l["event"]] = l
        for f in FILES:
            name, over = samples.dated(f["input"], now.date()), samples.deadline(f, now.date(), TZ)
            mine, size = logs.get(name, {}), sizes.get(name)
            if size is None:
                if now > over:
                    out[f["id"]] = "failed" if ("fetch", "error") in mine and "login" in mine["fetch", "error"]["message"] else "missing"
            elif size == 0 or ("process", "error") in mine or any(("push", "error") in logs.get(samples.dated(o, now.date()), {}) for o in f["outputs"]):
                out[f["id"]] = "failed"
            elif datetime.fromisoformat(mine["fetch", "success"]["@timestamp"]) > over:
                out[f["id"]] = "late"
        return {"time": now.isoformat(), "problems": out}

    def play(self, minutes):
        for _ in range(minutes * 3):
            self.later(seconds=20); self.tool.compare(self.problems())

    def runs(self): return {r["source"]: (r["name"], r["files"], r["result"], r["running"]) for r in self.tool.view()["runs"]}

    def test_stop_all_files_then_start_again(self):
        before = dict(self.store.files)
        self.tool.do("live", source="*", what="gone")
        self.assertEqual(self.store.files, before)  # nothing that is already there changes
        x = {s["name"]: s for s in self.tool.view()["sources"]}
        self.assertEqual((x["Card payments"]["do"], x["Card payments"]["result"], x["Card payments"]["next"]), ("gone", "wait", "15:30"))
        self.assertIn("next file is due at 15:30. The monitor should show it as missing from 15:31:00", x["Card payments"]["text"]); self.assertIn("tomorrow", x["Payroll"]["text"])
        self.assertEqual((x["Card payments"]["left"], x["Payroll"]["left"]), (((60 * 15 + 31) - (60 * 15 + 1)) * 60 - self.tool.now().second, None))  # the countdown on the page
        self.play(65)
        self.assertEqual(self.store.files, before)
        self.assertEqual(self.runs()["Card payments"], ("Stop new files", 2, "found", True)); self.assertEqual(self.runs()["Web orders"][1], 3)
        text = next(r["text"] for r in self.tool.view()["runs"] if r["source"] == "Card payments")
        self.assertRegex(text, r"missing at 15:31:\d\d, 30 min \d+ s after")
        beats = [l for l in self.store.logs.values() if l["event"] == "heartbeat" and l["@timestamp"] > "2026-12-29T11:01"]
        self.assertGreater(len(beats), 10)  # the logs still work, so the monitor can tell the difference
        self.tool.do("live", source="*", what="ok"); self.play(60)
        self.assertTrue(self.has("CARDS_20261229_1630")); self.assertFalse(self.has("CARDS_20261229_1600"))  # the missed files stay missing
        self.assertEqual(self.runs()["Card payments"], ("Stop new files", 2, "found", False))
        self.tool.do("late", source="*"); self.assertTrue(self.has("CARDS_20261229_1600")); self.assertEqual(self.problems()["problems"]["cards_1600"], "late")
        self.tool.do("case", case="normal"); self.play(1); self.assertEqual((self.problems()["problems"], self.tool.edits), ({}, {}))

    def test_every_problem_of_one_source(self):
        for what in samples.LIVE:
            with self.subTest(what):
                n = len([r for r in self.tool.runs])
                self.tool.do("live", source="Card payments", what=what); self.play(34)
                r = self.tool.view()["runs"][0]
                self.assertEqual((r["source"], r["name"], r["result"]), ("Card payments", samples.LIVE[what][0], "found"), r)
                self.assertEqual(len(self.tool.runs), n + 1); self.assertEqual({i[:5] for i in self.tool.edits}, {"cards"})
        self.assertEqual([r["running"] for r in self.tool.view()["runs"]], [True] + [False] * (len(samples.LIVE) - 1))

    def test_ready_made(self):
        self.tool.do("case", case="busy"); self.play(62)
        self.assertEqual({k: v[2] for k, v in self.runs().items()}, {s: "found" for s in ("Card payments", "Web orders", "Warehouse", "Bank")})  # this list has no more Store sales today
        self.assertEqual(self.tool.view()["case"], "busy")
        self.tool.do("case", case="easy"); self.assertEqual((self.tool.edits, self.problems()["problems"]), ({}, {}))
        self.play(35); self.assertEqual(set(self.problems()["problems"]), {"cards_1630"})
        self.tool.do("live", source="Card payments", what="ok"); self.assertEqual(self.tool.view()["case"], "")
        self.tool.do("case", case="normal"); self.assertEqual((self.tool.view()["case"], self.tool.edits), ("normal", {}))
        fresh, self.store = self.store, Fake()  # after going back to normal, nothing differs from a day without changes
        self.state.unlink(); self.start()
        self.assertEqual(fresh.files, self.store.files); self.assertEqual(set(fresh.logs), set(self.store.logs))

    def test_the_same_problem_goes_on_when_the_scenario_changes(self):
        self.tool.do("case", case="hard"); self.play(30)  # Web orders refuses the login
        since = lambda: next(s["since"] for s in self.tool.view()["sources"] if s["name"] == "Web orders")
        first, edits = since(), dict(self.tool.edits); self.assertTrue(edits)
        self.tool.do("case", case="busy"); self.assertEqual((since(), self.tool.edits), (first, edits)); self.play(40)
        self.tool.do("case", case="hard"); self.assertEqual(since(), first); self.assertEqual({x["do"] for x in self.tool.edits.values()}, {"login"})
        self.tool.do("case", case="hard"); self.assertEqual((since(), self.tool.done[0]["text"]), (first, "Hard: already running"))
        self.tool.do("live", source="*", what="login"); self.assertEqual(since(), first)
        self.tool.do("live", source="Web orders", what="gone"); self.assertNotEqual(since(), first)

    def test_monitor_that_does_not_find_it(self):
        self.tool.do("live", source="Card payments", what="gone"); self.later(minutes=31)
        self.tool.compare({"time": self.time.isoformat(), "problems": {}})
        self.assertEqual(self.runs()["Card payments"][2], "miss")
        self.tool.compare({"time": None, "problems": {}}); self.tool.do("live", source="Card payments", what="ok"); self.tool.do("case", case="normal")
        self.assertEqual(self.runs()["Card payments"][2], "none")
        self.tool.do("live", source="Bank", what="gone"); self.tool.do("live", source="Bank", what="ok"); self.assertNotIn("Bank", self.runs())  # no file was due

    def test_a_stopped_source_stays_stopped(self):
        self.time = self.time.replace(hour=23, minute=50); self.tool.tick()
        self.tool.do("live", source="Card payments", what="gone")
        self.tool = self.start(); self.assertEqual(self.tool.view()["sources"][-1]["do"], "gone")  # after a restart
        self.play(45)  # and after midnight
        self.assertFalse(self.has("CARDS_20261230")); self.assertTrue(self.has("ORDERS_20261230")); self.assertEqual(self.runs()["Card payments"], ("Stop new files", 2, "found", True))

    def test_other_expected_files_start_again(self):
        self.tool = app.Tool(self.store, self.state, lambda: self.time)
        self.tool.set_expected({"utc_offset_hours": 4, "files": FILES[:-1]}); self.tool.tick()
        self.assertEqual(self.store.resets, 2)

    def test_restart_goes_on_where_it_stopped(self):
        self.tool.do("delete", "payroll")
        self.time += timedelta(hours=1); self.tool = self.start()
        self.assertEqual(self.store.resets, 1); self.assertFalse(self.has("PAY_")); self.assertTrue(self.has("TXN_20261229_1600"))
        self.store.start_empty(); self.tool = self.start()  # docker compose down -v in the monitor's folder
        self.assertEqual(self.store.resets, 3); self.assertTrue(self.has("PAY_"))

    def test_new_day_starts_clean(self):
        self.tool.do("delete", "payroll")
        self.time = datetime(2026, 12, 30, 0, 0, 30, tzinfo=TZ); self.tool.tick()
        self.assertEqual((self.tool.edits, self.store.resets), ({}, 1))
        self.assertTrue(self.has("bank/2026-12-30/inbound/TXN_20261230_0000")); self.assertTrue(self.has("/2026-12-29/"))
        self.time += timedelta(days=9); self.tool.tick(); self.assertFalse(self.has("/2026-12-29/"))

    def test_s3_down_is_tried_again(self):
        self.store.fail = True
        with self.assertRaises(OSError):
            self.later(hours=1)
        self.store.fail = False; self.later(seconds=1)
        self.assertTrue(self.has("TXN_20261229_1600"))

    def test_web(self):
        s = app.serve(self.tool, "127.0.0.1", 0); self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        url, op = f"http://127.0.0.1:{s.server_port}", urllib.request.build_opener(urllib.request.ProxyHandler({}))
        post = lambda origin=url, **q: op.open(urllib.request.Request(url + "/do", urllib.parse.urlencode(q).encode(), {"Origin": origin})).read()
        self.assertEqual(post(action="delete", file="payroll"), b"ok")
        x = json.load(op.open(url + "/state?source=Payroll"))
        self.assertEqual([(r["name"], r["state"], r["here"]) for r in x["rows"]], [("PAY_20261229.csv", "Not there", False)])
        self.assertIn("inbound/PAY_20261229.csv", x["done"][0]["removed"]); self.assertEqual(len(x["done"][0]["logs"]), 3)
        self.assertEqual(json.load(op.open(url + "/state?find=orders_20261229_23"))["found"], 3)
        with self.assertRaises(urllib.error.HTTPError) as e:
            post("http://evil.example", action="delete", file="stock")
        self.assertEqual(e.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as e:
            post(action="late", file="txn_2300")
        self.assertEqual(e.exception.code, 400)

    def test_other_servers_are_refused(self):
        with mock.patch.object(store, "S3_URL", "https://s3.example.com"), self.assertRaisesRegex(SystemExit, "only writes to the test services"):
            store.Store()

    def test_file_size_is_exact(self):
        for source in [*samples.ROWS, "Another source"]:
            for n in (0, 5, 20000):
                self.assertEqual(len(samples.body(source, n)), n)


if __name__ == "__main__":
    unittest.main()
