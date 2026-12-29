"""The web server, the expected files and learning from old logs."""
import json, tempfile, threading, unittest, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
import experience, live, monitor, sources
from checker import check_day
from expected import expand
from fake_data import make_day

ROOT = Path(__file__).resolve().parent.parent
CFG = live.load_config(ROOT / "config.json")
TZ = timezone(timedelta(hours=4))
NOW = datetime(2026, 12, 29, 15, 0, tzinfo=TZ)


class App(unittest.TestCase):
    def monitor(self, sc=None, ai=False):
        t = tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        m = monitor.Monitor(CFG, ai, Path(t.name))
        m.today = lambda: NOW
        day = make_day(CFG, NOW.date(), {f["id"]: "ok" for f in CFG["files"]} | (sc or {}))
        p = mock.patch.object(live, "read_all", return_value=(*day, [])); p.start(); self.addCleanup(p.stop)
        return m

    def get(self, m, path, data=None):
        s = monitor.serve(m, "127.0.0.1", 0); self.addCleanup(s.server_close); self.addCleanup(s.shutdown)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{s.server_port}{path}", data) as r:
            return r.read().decode()

    def test_expected_files(self):
        self.assertEqual(len(CFG["files"]), 2998)
        got = expand([{"id": "a", "input": "A_{date}_{time}.x", "outputs": ["B_{time}"], "from": "10:00", "every_min": .5, "count": 3}])
        self.assertEqual([(f["id"], f["due"], f["outputs"]) for f in got], [("a_1000", "10:00", ["B_1000"]), ("a_1000_2", "10:00", ["B_1000_2"]), ("a_1001", "10:01", ["B_1001"])])
        with self.assertRaises(ValueError):
            expand([{"id": "a", "due": "10:00"}] * 2)

    def test_page_shows_problems_and_has_no_test_buttons(self):
        m = self.monitor({"payroll": "not_found"})
        m.step()
        page, home = self.get(m, "/status.html"), self.get(m, "/")
        self.assertIn("1 of 2998 files need attention", page)
        self.assertIn("not due yet", page)
        self.assertEqual(home.count("<button"), 0)
        for word in ("data-edit", "Add good", "Normal day", "Busy day", "Easy", "Medium", "S3 files"):
            self.assertNotIn(word, page + home)
        self.assertEqual(len(json.loads(self.get(m, "/expected.json"))["files"]), 2998)
        self.assertIn("Last file arrived at 14:59", page)
        self.assertEqual(json.loads(self.get(m, "/problems.json")), {"time": m.rep["now"], "problems": {"payroll": "missing"}})
        with self.assertRaises(urllib.error.HTTPError):  # the monitor accepts no changes
            self.get(m, "/edit", b"action=delete&file=payroll")

    def test_ai_is_asked_once_while_files_keep_coming(self):
        m, calls = self.monitor({f["id"]: "auth" for f in CFG["files"] if f["source"] == "Web orders" and f["due"] >= "13:00"}, True), []

        def ask(cfg, prompt, fields):
            calls.append(prompt)
            return {k: "text " + k for k in fields}
        with mock.patch("explain.ask", ask):
            m.step(); self.assertIn("AI is writing", m.now["text"]); m.write_ai(); m.ai_busy = False
            self.assertEqual(len(calls), 2)  # one common cause and the summary
            for i in range(3):
                m.today = lambda: NOW + timedelta(minutes=i)
                m.step()
        self.assertFalse(m.ai_busy); self.assertEqual(len(calls), 2)
        self.assertIn("text summary", m.html); self.assertIn("text reason", m.html)

    def test_a_change_between_two_reads_raises_no_alert(self):
        m = self.monitor()
        good, half = live.read_all(CFG, NOW.date()), None
        half = ([o for o in good[0] if o["key"] != "outbound/STOCK_20261229.csv"], good[1], [])
        reads = iter([good, good, half, good, good, half, half])
        with mock.patch.object(live, "read_all", side_effect=lambda *a: next(reads)), mock.patch("time.sleep"):
            m.step(); self.assertIn("No problems found", m.html)
            m.step(); self.assertIn("No problems found", m.html)
            m.step(); self.assertIn("1 of 2998 files need", m.html)  # still wrong at the second look, so it is real
        self.assertEqual((m.folder / "alerts.log").read_text().count("\n"), 1)

    def test_files_saved_while_reading_are_seen(self):
        """The logs of a file added by hand carry the times of the morning, but S3 says when its output was really saved."""
        m, clock = self.monitor(), [0]
        good = live.read_all(CFG, NOW.date())
        new = lambda sec: ([o | {"last_modified": (NOW + timedelta(seconds=sec)).isoformat()} if o["key"] == "outbound/STOCK_20261229.csv" else o for o in good[0]], good[1], [])
        def read(*a):
            clock[0] += 3  # reading takes 3 seconds; the output is saved in the second before the end
            return new(clock[0] - 1)
        with mock.patch.object(live, "read_all", side_effect=read), mock.patch.object(live.time, "monotonic", side_effect=lambda: clock[0]), mock.patch("time.sleep"):
            m.step()
        self.assertIn("No problems found", m.html)
        self.assertFalse((m.folder / "alerts.log").exists())

    def test_no_alert_while_a_file_keeps_changing(self):
        m = self.monitor()
        good = live.read_all(CFG, NOW.date())
        half = ([o for o in good[0] if o["key"] != "outbound/STOCK_20261229.csv"], good[1], [])
        reads = iter([half, good, half, good, half, good, good])
        with mock.patch.object(live, "read_all", side_effect=lambda *a: next(reads)), mock.patch("time.sleep"):
            m.step()  # five looks, all different
            m.step()
        self.assertFalse((m.folder / "alerts.log").exists())

    def test_hour_of_a_very_late_file(self):
        f = lambda due, seen: {"due": due, "stages": {"fetch": {"time": seen}}}
        self.assertEqual([experience.hour_of(f(*x)) for x in (("07:30", "21:20"), ("07:30", None), ("00:05", "23:55"), ("00:05", "21:00"))], [21, 7, 0, 21])

    def test_learns_from_old_logs(self):
        m = self.monitor()
        old = lambda cfg, day, arrivals_only: make_day(cfg, day, {f["id"]: "ok" for f in cfg["files"]})[1]
        with mock.patch.object(monitor, "read_elastic", old), mock.patch.object(monitor, "LOOK_BACK", 8):
            m.past = m.learn()
        m.step()
        x = m.rep["experience"]["Web orders"]
        self.assertEqual((x["days"], x["state"]), (8, "ok"))
        self.assertIn("From 16 an hour at the quietest to 103 an hour", x["text"])

    def test_old_logs_replace_what_was_remembered(self):
        m = self.monitor()
        (m.folder / "experience.json").write_text(json.dumps({"Bank": {"2026-12-28": {"hours": [1] * 24, "until": 24}}}))
        m.past = {"Bank": {"2026-12-28": {"hours": [12] * 24, "until": 24}}}
        m.step()
        self.assertEqual(json.loads((m.folder / "experience.json").read_text())["Bank"]["2026-12-28"]["hours"][0], 12)

    def test_sources_that_stop_together(self):
        stopped = {f["id"]: "not_found" for f in CFG["files"] if f["source"] in ("Bank", "Card payments") and "14:20" < f["due"] < "15:00"}
        m = self.monitor(stopped)
        m.step()
        self.assertEqual({g["name"]: g["evidence"][-1] for g in m.rep["groups"]}, {"Bank": "The same problem is also at: Card payments", "Card payments": "The same problem is also at: Bank"})

    def test_arrival_time_comes_from_the_log(self):
        s3, logs = make_day(CFG, NOW.date(), {f["id"]: "ok" for f in CFG["files"]})
        saved = [o | {"last_modified": NOW.isoformat()} for o in s3 if o["last_modified"] <= NOW.astimezone(timezone.utc).isoformat()]
        extra = {"key": "inbound/PAY_1.csv", "size": 1, "last_modified": NOW.isoformat()}  # its log line has not come yet
        with mock.patch.object(sources, "read_s3", return_value=[*saved, extra]), mock.patch.object(sources, "read_elastic", return_value=logs):
            rep = check_day(CFG, NOW.date(), NOW, *sources.read_all(CFG, NOW.date())[:2])
        self.assertEqual({f["status"] for f in rep["files"]}, {"on_time", "waiting"}); self.assertEqual(rep["unexpected"], [])
        with mock.patch.object(sources, "read_s3", return_value=saved), mock.patch.object(sources, "read_elastic", side_effect=OSError("down")):
            rep = check_day(CFG, NOW.date(), NOW, *sources.read_all(CFG, NOW.date())[:2])
        self.assertEqual({f["status"] for f in rep["files"]}, {"unknown"})  # not "late"


if __name__ == "__main__":
    unittest.main()
