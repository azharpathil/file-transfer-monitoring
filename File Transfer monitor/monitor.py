"""The monitor with its web page. It only reads S3 and Elastic; it never writes there.

  python monitor.py          then open http://localhost:8082
  add --no-ai to skip Ollama

It checks every few seconds. The rules decide at once; the AI text follows when Ollama has answered.
"""
import argparse, copy, json, os, threading, time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from checker import PROBLEMS, parse
from experience import NEED, arrival_hour
from explain import explain
from live import check, load_config
from sources import read_elastic

OUT = Path("output")
LOOK_BACK = 28  # days of old logs used to learn each source's traffic
AI_PAUSE = 60  # seconds before Ollama is asked again after it did not answer


def settings(path):
    cfg = load_config(path)
    env = os.environ
    cfg["ollama"].update({k: env[n] for k, n in (("url", "OLLAMA_URL"), ("model", "OLLAMA_MODEL")) if env.get(n)}, keep_alive="60m")
    cfg["s3"]["endpoint_url"] = env.get("S3_URL") or cfg["s3"]["endpoint_url"]
    cfg["elastic"]["url"] = env.get("ES_URL") or cfg["elastic"]["url"]
    return cfg


def arrivals(cfg, day):
    """Files that arrived per hour and source on an earlier day, from the logs. {} if there are none."""
    tz, seen, out = timezone(timedelta(hours=cfg["utc_offset_hours"])), {}, {}
    for l in read_elastic(cfg, day, arrivals_only=True):
        if l["stage"] == "fetch" and l["event"] in ("success", "uploaded") and l["file"]:
            seen.setdefault(l["file"], parse(l["@timestamp"]).astimezone(tz).hour)
    if not seen:
        return {}
    for f in cfg["files"]:
        hours = out.setdefault(f["source"], {"hours": [0] * 24, "until": 24})["hours"]
        h = seen.get(f["input"].replace("{date}", f"{day:%Y%m%d}"))
        if h is not None:
            hours[arrival_hour(h, f["due"])] += 1
    return out


class Monitor:
    def __init__(self, cfg, use_ai=True, folder=OUT):
        self.cfg, self.use_ai, self.folder = cfg, use_ai, folder
        self.lock, self.wake = threading.Lock(), threading.Event()
        self.html, self.now, self.rep = '<meta http-equiv="refresh" content="2"><p>The first check is running...</p>', {"text": "The first check is running..."}, None
        self.texts, self.past, self.ai_error, self.ai_next, self.ai_busy = {}, {}, None, 0, False

    def today(self):
        return datetime.now(timezone(timedelta(hours=self.cfg["utc_offset_hours"])))

    def step(self):
        now, every = self.today(), self.cfg["live"]["check_every_sec"]
        with self.lock:
            texts, past = dict(self.texts), copy.deepcopy(self.past)
        rep = check(self.cfg, now.date(), now, False, self.folder, "", every, texts, past, refresh=2, settle=1)
        html = (self.folder / "status.html").read_text(encoding="utf-8")
        to_do = any(x.get("explained_by") == "standard" for x in rep["files"] + rep["groups"]) or (rep["summary_by"] == "standard" and any(f["status"] in PROBLEMS for f in rep["files"]))
        ask = self.use_ai and to_do and not self.ai_busy and time.monotonic() >= self.ai_next
        read = "Read from S3 and Elastic" if rep["s3_ok"] and rep["logs_ok"] else "S3 or Elastic could not be read completely"
        ai = ("AI is off." if not self.use_ai else "AI is writing the explanations..." if self.ai_busy or ask else "" if not to_do else
              "AI not reachable, so standard explanations are used. Check Ollama." if self.ai_error else "Some explanations are standard texts.")
        with self.lock:
            self.html, self.rep, self.now = html, rep, {"text": f"{read} at {self.today():%H:%M:%S}. {ai}".strip()}
        if ask:
            self.ai_busy = True
            self.wake.set()

    def write_ai(self):
        """Fills in the AI texts that are still missing. The next check shows them."""
        with self.lock:
            rep = copy.deepcopy(self.rep)
        cache = dict(rep["ai"])
        explain(self.cfg, rep, PROBLEMS, True, cache)
        with self.lock:
            self.texts = cache
        if rep["ai_error"] and rep["ai_error"] != self.ai_error:
            print(f"AI not reachable: {rep['ai_error']}", flush=True)
        self.ai_error = rep["ai_error"]
        left = rep["summary_by"] == "standard" or any(x.get("explained_by") == "standard" for x in rep["files"] + rep["groups"])
        self.ai_next = time.monotonic() + (AI_PAUSE if left else 0)

    def ai_worker(self):
        while True:
            self.wake.wait()
            self.wake.clear()
            try:
                self.write_ai()
            except Exception as e:  # keep monitoring
                print(f"AI step failed: {type(e).__name__}: {e}", flush=True)
                self.ai_next = time.monotonic() + AI_PAUSE
            self.ai_busy = False

    def learn(self):
        """Learns the traffic of earlier days from their logs, so the pattern is known soon after the first start."""
        found = {}
        for back in range(1, LOOK_BACK + 1):
            day = self.today().date() - timedelta(days=back)
            for source, hours in arrivals(self.cfg, day).items():
                found.setdefault(source, {})[str(day)] = hours
        return found

    def learn_worker(self):
        last = None
        while True:
            try:
                found = self.learn()
                # Used only when two readings agree, so logs that are still being written are not learned half
                if found == last and max(map(len, found.values()), default=0) >= NEED:
                    with self.lock:
                        self.past = found
                    return
                last = found
            except Exception:  # Elastic is still starting, or the index does not exist yet
                last = None
            time.sleep(10)

    def run(self):
        threading.Thread(target=self.learn_worker, daemon=True).start()
        if self.use_ai:
            threading.Thread(target=self.ai_worker, daemon=True).start()
        while True:
            began = time.monotonic()
            try:
                self.step()
            except Exception as e:  # keep monitoring; the page warns if checks keep failing
                print(f"CHECK FAILED: {type(e).__name__}: {e}", flush=True)
            time.sleep(max(1, self.cfg["live"]["check_every_sec"] - (time.monotonic() - began)))


HOME = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>File transfer monitoring</title><meta name="viewport" content="width=device-width,initial-scale=1"><style>
:root{color-scheme:light dark}body{margin:0;height:100vh;display:flex;flex-direction:column;font:14px/1.4 "Segoe UI",system-ui,sans-serif;background:light-dark(#fff,#120d0b);color:light-dark(#111,#f6efec)}
p{margin:0;padding:8px 18px;border-bottom:2px solid currentColor}iframe{flex:1;border:0;width:100%}</style></head><body>
<p id=s>&nbsp;</p><iframe src="/status.html" title="Status page"></iframe><script>
const s=document.getElementById("s");
async function look(){try{s.textContent=(await(await fetch("/now",{cache:"no-store"})).json()).text}catch{s.textContent="The monitor does not answer. Check: docker compose ps"}}
look();setInterval(look,1000)</script></body></html>"""


def serve(m, host, port):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, body, code=200, kind="text/html"):
            b = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            path = self.path.partition("?")[0]
            if path == "/expected.json":  # other tools can read which files are expected
                return self.reply(json.dumps({"utc_offset_hours": m.cfg["utc_offset_hours"], "files": m.cfg["files"]}), kind="application/json")
            with m.lock:
                html, now, rep = m.html, dict(m.now), m.rep
            if path == "/problems.json":  # the test tool reads here if the monitor found what it did
                bad = {f["id"]: f["status"] for f in rep["files"] if f["status"] in PROBLEMS} if rep else {}
                return self.reply(json.dumps({"time": rep and rep["now"], "problems": bad}), kind="application/json")
            if path == "/":
                return self.reply(HOME)
            if path == "/status.html":
                return self.reply(html)
            if path == "/now":
                return self.reply(json.dumps(now), kind="application/json")
            self.reply("Not found", 404, "text/plain")

        def log_message(self, *a):
            pass

    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--host", default="127.0.0.1")
    a.add_argument("--port", type=int, default=8082)
    a.add_argument("--config", default="config.json")
    a.add_argument("--no-ai", action="store_true")
    a = a.parse_args()
    m = Monitor(settings(a.config), not a.no_ai)
    threading.Thread(target=m.run, daemon=True).start()
    print(f"Open http://localhost:{a.port}  (Ollama: {'off' if a.no_ai else m.cfg['ollama']['url']}). Ctrl+C stops it.", flush=True)
    try:
        serve(m, a.host, a.port).serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
