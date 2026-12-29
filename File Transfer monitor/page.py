"""Turns a report into one self-contained HTML page. It loads nothing from the internet."""
from html import escape as e
from experience import hour_of

LABEL = {"on_time": "On time", "late": "Late", "missing": "Missing", "failed": "Failed", "waiting": "Not due yet", "unknown": "Unknown"}
TRAFFIC = {"ok": "Normal", "spike": "Spike", "stopped": "Stopped", "backlog": "Piling up", "duplicates": "Sent twice", "unknown": "Unknown"}
HABIT = {"ok": "Normal traffic", "quiet": "Quieter than normal", "busy": "Busier than normal", "learning": "Learning"}
ROWS = 40  # most files listed in one window
ORDER = ["missing", "failed", "unknown", "late", "waiting", "on_time"]
STAGES = (("fetch", "Fetch"), ("process", "Process"), ("push", "Push"))
CSS = """
:root{color-scheme:light dark;--bg:light-dark(#fff,#120d0b);--ink:light-dark(#111,#f6efec);--dim:light-dark(#595959,#b5aaa5);--line:light-dark(#d9d9d9,#3d322d);--soft:light-dark(#f2f2f2,#241c18)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 "Segoe UI",system-ui,sans-serif}
.w{max-width:1160px;margin:auto;padding:0 18px}header{background:#ff4a1c;color:#140500;padding:26px 0 28px}
h1{font-size:clamp(34px,7vw,56px);line-height:1.02;margin:10px 0 14px;font-weight:800;letter-spacing:-.02em;max-width:32ch}h2{font-size:26px;margin:38px 0 12px;line-height:1.1}
header p{margin:0 0 6px;max-width:64ch}.big{font-size:18px}.small{font-size:14px}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,250px),1fr));gap:14px}.card{display:flex;flex-direction:column;align-items:flex-start;gap:4px;padding:16px 18px 14px;font:inherit;text-align:left;color:inherit;background:var(--bg);border:2px solid var(--line);cursor:pointer}.card.bad{border-color:var(--ink)}.card:hover{background:var(--soft)}.card h3{margin:8px 0 0;font-size:22px;line-height:1.2;overflow-wrap:anywhere}.card u{margin-top:auto;padding-top:8px;font-weight:700;font-size:14px}.more{display:flex;flex-wrap:wrap;gap:10px;margin-top:18px}
.btn{font:inherit;font-weight:700;padding:8px 14px;min-height:42px;border:2px solid currentColor;background:transparent;color:inherit;cursor:pointer}.card:focus-visible,.btn:focus-visible{outline:3px solid #ff4a1c;outline-offset:2px}[hidden]{display:none!important}
dialog{width:min(980px,94vw);max-width:none;max-height:90vh;padding:0;border:2px solid var(--ink);background:var(--bg);color:var(--ink);overflow:hidden}dialog[open]{display:flex;flex-direction:column}dialog::backdrop{background:#140500b3}.bar1{display:flex;justify-content:space-between;align-items:center;gap:14px;padding:14px 20px;border-bottom:2px solid var(--ink)}.bar1 h2{margin:0;overflow-wrap:anywhere}#body{overflow:auto;padding:14px 20px 22px}#body h3.part{margin:18px 0 8px;font-size:19px}.top{display:flex;flex-wrap:wrap;gap:6px 12px;margin-bottom:6px}
.tag{display:inline-block;padding:2px 9px;font-size:14px;font-weight:700;border:2px solid transparent;white-space:nowrap}
.missing{background:#ff4a1c;color:#140500}.failed{background:light-dark(#111,#f6efec);color:light-dark(#fff,#120d0b)}.late{background:#ffc233;color:#221600}.unknown{border-color:currentColor;border-style:dashed}.waiting{border-color:var(--line);color:var(--dim)}.on_time,.ok{background:var(--soft)}
.prob{border-top:2px solid var(--ink);padding:16px 0 20px;display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.6fr);gap:6px 32px}.prob h3{margin:8px 0 2px;font-size:19px;overflow-wrap:anywhere}.prob p{margin:0 0 9px}.dim{color:var(--dim);font-size:14px}
.row{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,2fr) 92px;gap:16px;align-items:center;border-top:1px solid var(--line);padding:11px 0}.row b{overflow-wrap:anywhere}
.pipe{display:grid;grid-template-columns:repeat(3,1fr);gap:3px}.pipe span{padding:6px 9px;font-size:14px;line-height:1.25}.pipe .pending{outline:1px dashed var(--line);outline-offset:-1px;color:var(--dim)}
.card .pipe{width:100%;margin-top:8px}.card .pipe span{padding:5px 7px;font-size:13px}.full span{padding:10px 12px;font-size:15px}
.hours{display:block;width:100%;height:auto}.hours .bar{fill:light-dark(#6b6b6b,#a39893)}.hours .wrong{fill:#ff4a1c}.hours .hit{fill:transparent}.hours text{fill:var(--dim);font-size:14px}.card .hours{margin-top:8px}.key{display:flex;flex-wrap:wrap;gap:4px 18px;margin-top:6px}.key i{display:inline-block;width:12px;height:12px;margin-right:6px}.k1{background:light-dark(#6b6b6b,#a39893)}.k2{background:#ff4a1c}.key .k3{height:3px;background:var(--ink);vertical-align:middle}.hours line{stroke:var(--ink);stroke-width:3}.quiet,.busy{background:#ffc233;color:#221600}.learning{border-color:var(--line);color:var(--dim)}
.feeds{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:26px 32px}.feed{border-top:2px solid var(--ink);padding-top:12px}.feed h3{margin:8px 0 2px;font-size:19px}.feed p{margin:0 0 6px}.feed svg{display:block;width:100%;height:auto;margin:8px 0 2px;overflow:visible}.feed .bar{fill:light-dark(#6b6b6b,#a39893)}.feed .hit{fill:transparent}.feed g:hover .bar{fill:var(--ink)}.feed line{stroke:var(--dim);stroke-dasharray:4 3}.feed text{fill:var(--dim);font-size:11px}.spike,.backlog{background:#ff4a1c;color:#140500}.stopped{background:light-dark(#111,#f6efec);color:light-dark(#fff,#120d0b)}.duplicates{background:#ffc233;color:#221600}
footer{padding:26px 0 44px}@media(max-width:680px){.prob{grid-template-columns:1fr}.row{grid-template-columns:minmax(0,1fr) auto;gap:8px}.pipe{grid-column:1/-1;grid-row:2}}
"""


# The page shows one card per source. A click opens that source's files in a window.
# New results are swapped in without a reload, so an open window stays open and keeps its place.
SCRIPT = """<script>
const win=document.getElementById("win"),body=document.getElementById("body"),every=EVERY;let open="";
const all=q=>[...document.querySelectorAll(q)];
function fill(){const d=all("[data-win]").find(x=>x.dataset.win===open);if(!d)return win.close();
document.getElementById("name").textContent=d.dataset.title;if(body.innerHTML!==d.innerHTML)body.innerHTML=d.innerHTML}
document.addEventListener("click",ev=>{const b=ev.target.closest("[data-open]");if(b){open=b.dataset.open;win.showModal();fill();body.scrollTop=0}
else if(ev.target===win||ev.target.id==="close")win.close()});
win.addEventListener("close",()=>{const b=all("[data-open]").find(x=>x.dataset.open===open);open="";if(b)b.focus()});
function stop(){const p=document.getElementById("stop");if(p)p.hidden=Date.now()/1000-p.dataset.made<p.dataset.limit}
async function update(){if(location.protocol==="file:"){if(!open)location.reload();return}
try{const r=await fetch(location.href,{cache:"no-store"});if(!r.ok)return;const n=new DOMParser().parseFromString(await r.text(),"text/html");
for(const q of ["header","main"]){const a=document.querySelector(q),b=n.querySelector(q);if(!b)return;if(a.innerHTML!==b.innerHTML){
const f=a.contains(document.activeElement)?document.activeElement.dataset.open:null;a.innerHTML=b.innerHTML;
if(f){const x=all("[data-open]").find(x=>x.dataset.open===f);if(x)x.focus()}}}
if(open)fill();stop()}catch{}}
stop();setInterval(stop,1000);if(every)setInterval(update,every*1000)</script>"""


def file_row(f):
    cells = ""
    for k, name in STAGES:
        s = f["stages"][k]
        text = s["time"] or ""
        if s["state"] not in ("ok", "pending"):
            text = (text + " " + LABEL[s["state"]].lower()).strip()
        cells += f'<span class="{s["state"]}">{name}<br>{e(text) or "&ndash;"}</span>'
    return f'<div class=row><div><b>{e(f["file"])}</b><div class=dim>Due {e(f["due"])}</div></div><div class=pipe>{cells}</div><div><span class="tag {f["status"]}">{LABEL[f["status"]]}</span></div></div>'


def by(w):
    return "Standard explanation (AI not used)" if w == "standard" else f"Explained by {w}"


def group_box(g):
    more = f"<br>and {len(g['files']) - 8} more" if len(g["files"]) > 8 else ""
    return (f'<section class=prob><div><span class="tag {g["status"]}">{LABEL[g["status"]]}</span> together at {g["stage"]}<h3>{e(g["name"])}: {g["count"]} files, one cause</h3>'
            f'<div class=dim>{"<br>".join(e(x) for x in g["files"][:8])}{more}<br>Owner: {e(g["owner"])}</div></div>'
            f'<div><p><b>Common cause:</b> {e(g["reason"])}</p><p><b>Next step:</b> {e(g["next_step"])}</p>'
            f'<div class=dim>Evidence: {e(". ".join(g["evidence"]))}.<br>{e(by(g["explained_by"]))}</div></div></section>')


def problem_box(f):
    return (f'<section class=prob><div><span class="tag {f["status"]}">{LABEL[f["status"]]}</span> at {f["stage"]}<h3>{e(f["file"])}</h3>'
            f'<div class=dim>{e(f["source"])} to {e(f["destination"])}<br>Due {e(f["due"])}. Owner: {e(f["owner"])}</div></div>'
            f'<div><p><b>Likely reason:</b> {e(f["reason"])}</p><p><b>{"Check first" if f["status"] == "missing" else "Next step"}:</b> {e(f["next_step"])}</p>'
            f'<div class=dim>Evidence: {e(". ".join(f["evidence"]))}.<br>{e(by(f["explained_by"]))}</div></div></section>')


def phases(files, full=False):
    """How far the files of one source are: one box per phase, coloured by its worst file."""
    out = []
    for k, name in STAGES:
        states = [f["stages"][k]["state"] for f in files]
        done = sum(x in ("ok", "late") for x in states)
        now = [f["stages"][k]["state"] for f in files if f["status"] != "waiting"] or ["pending"]
        worst = next((x for x in ("missing", "failed", "unknown", "late", "pending") if x in now), "ok")
        text = f"{done} of {len(files)}" if full or len(files) < 100 else f"{done}/{len(files)}"
        if full:
            text += " done"
            for x, word in (("missing", "missing"), ("failed", "failed"), ("unknown", "unknown"), ("late", "late"), ("pending", "not started")):
                if x in states:
                    text += f"<br>{states.count(x)} {word}"
        out.append(f'<span class="{worst}"><b>{name}</b><br>{text}</span>')
    return f'<{"div" if full else "span"} class="pipe{" full" if full else ""}">{"".join(out)}</{"div" if full else "span"}>'


def hour_chart(files, hours, full=False, normal=None):
    files = [f for f in files if f["status"] != "waiting" or f["stages"]["fetch"]["time"]]  # not the files of later today
    """Files per hour of one source. Grey is fine, orange has a problem, the line is the learned normal. Each source has its own scale."""
    bars = [[0, 0] for _ in range(hours)]
    for f in files:
        bars[min(hour_of(f), hours - 1)][bool(f.get("reason"))] += 1
    top, w, h = max(map(sum, bars)), 900 if full else 300, 110 if full else 34
    normal = (normal or [])[:hours] if full else []
    top = max([top] + [m for _, m, _ in normal]) or 1
    step, bad = w / hours, sum(b for _, b in bars)
    s = [f'<svg class=hours viewBox="0 0 {w} {h + (20 if full else 0)}" role=img aria-label="Files per hour from 00:00: {", ".join(str(a + b) for a, b in bars)}. With problems: {bad}">']
    for i, (good, wrong) in enumerate(bars):
        y = h
        usual = f", normally {normal[i][0]:.0f} to {normal[i][2]:.0f}" if i < len(normal) else ""
        s.append(f"<g><title>{i:02}:00 to {i + 1:02}:00: {good + wrong} files, {wrong} with problems{usual}</title><rect class=hit x={i * step:.1f} y=0 width={step:.1f} height={h} />")
        for n, kind in ((good, "bar"), (wrong, "wrong")):
            if n:
                size = max(n / top * (h - 2), 2)
                y -= size
                s.append(f'<rect class={kind} x={i * step + 1:.1f} y={y:.1f} width={step - 2:.1f} height={size:.1f} />')
        if i < len(normal):
            s.append(f'<line x1={i * step + 1:.1f} x2={(i + 1) * step - 1:.1f} y1={h - normal[i][1] / top * (h - 2):.1f} y2={h - normal[i][1] / top * (h - 2):.1f} />')
        s.append("</g>")
        if full and i % 3 == 0:
            s.append(f'<text x={i * step + 1:.1f} y={h + 15}>{i:02}:00</text>')
    line = "<span><i class=k3></i>Learned normal</span>" if normal else ""
    return "".join(s) + "</svg>" + (f'<div class="dim key"><span><i class=k1></i>No problem</span><span><i class=k2></i>With a problem</span>{line}<span>Most in one hour: {top:.0f}</span></div>' if full else "")


def feed_chart(t, top):
    """Files per minute, 15 bars, same scale for every feed. The dashed line is this feed's normal maximum."""
    n, h, w = len(t["bars"]), 70, 300
    step, y = w / n, lambda v: h - v / top * h
    s = [f'<svg viewBox="0 -12 {w} {h + 28}" role="img" aria-label="{e(t["name"])}, files per minute, oldest first: {", ".join(map(str, t["bars"]))}">']
    for i, v in enumerate(t["bars"]):
        ago = n - 1 - i
        tip = f"{v} files, " + ("last minute" if ago == 0 else f"{ago} to {ago + 1} min ago")
        s.append(f'<g><title>{tip}</title><rect class=hit x="{i * step:.1f}" y="-12" width="{step:.1f}" height="{h + 12}"/>'
                 + (f'<rect class=bar x="{i * step + 1:.1f}" y="{y(v):.1f}" width="{step - 2:.1f}" height="{h - y(v):.1f}" rx="2"/>' if v else "") + "</g>")
    lim = y(t["max_per_min"])
    s.append(f'<line x1="0" x2="{w}" y1="{lim:.1f}" y2="{lim:.1f}"/><text x="0" y="{lim - 3:.1f}">normal max {t["max_per_min"]}/min</text>'
             f'<text x="0" y="{h + 13}">{n} min ago</text><text x="{w}" y="{h + 13}" text-anchor="end">now, {t["bars"][-1]}/min</text></svg>')
    return "".join(s)


def render(rep, sample=False, refresh=None, live=None):
    """live = {"stale_after": seconds, "generated": epoch seconds, "note": text, "alerts": [...]}"""
    files = sorted(rep["files"], key=lambda f: (ORDER.index(f["status"]), f["due"]))
    bad = [f for f in files if f.get("reason")]
    title = f"{len(bad)} of {len(files)} files need attention" if bad else "No problems found so far"
    note = e(live["note"]) if live else ""
    ai = f'<p>{e(rep["summary"])} <span class=small>(AI summary by {e(rep["summary_by"])})</span></p>' if rep["summary_by"] != "standard" else ""
    h = ['<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>File transfer status</title>',
         '<meta name="claude:search" content="Status page for daily file transfers. Shows late, missing and failed files by source, the stage that broke (fetch, process or push), the likely reason and the next step.">',
         '<meta name="viewport" content="width=device-width,initial-scale=1">', f'<noscript><meta http-equiv="refresh" content="{int(refresh)}"></noscript>' if refresh else "",
         f"<style>{CSS}</style></head><body><header><div class=w>",
         f"<div>File transfer status, {e(rep['day'])}, checked at {e(rep['now'][11:16])}{note}</div><h1>{title}</h1>",
         f'<p class=big>{e(rep["counted"])}</p>{ai}<p class=small>Counted by rules{". Sample data" if sample else ""}</p>']
    if live:
        h.append(f'<p id=stop data-made="{live["generated"]:.0f}" data-limit="{live["stale_after"]}" hidden><b>This page has stopped updating. Check that the monitor is running.</b></p>')
    if not rep["s3_ok"]:
        h.append("<p><b>S3 could not be read, so statuses are unknown.</b></p>")
    if not rep["logs_ok"]:
        h.append("<p><b>Elastic logs are not up to date, so some statuses are unknown.</b></p>")
    h.append("</div></header><main class=w><h2>Data sources</h2><div class=cards>")
    rank = lambda s: min(ORDER.index(f["status"]) for f in files if f["source"] == s)
    windows = []
    # The source with the worst problem comes first
    for s in sorted(dict.fromkeys(f["source"] for f in rep["files"]), key=rank):
        mine = [f for f in files if f["source"] == s]
        wrong = [f for f in mine if f.get("reason")]
        groups = [g for g in rep.get("groups", []) if s in g["sources"]]
        counts = {k: n for k in ORDER if (n := sum(f["status"] == k for f in mine))}
        status = "on_time" if "on_time" in counts and ORDER[rank(s)] == "waiting" else ORDER[rank(s)]  # files of later today are no news
        text = f"{len(wrong)} of {len(mine)} files with problems" if wrong else f"{len(mine)} file{'s' if len(mine) > 1 else ''}, no problems"
        x = rep.get("experience", {}).get(s)
        hours = int(rep["now"][11:13]) + 1
        odd = f'<span class="tag {x["state"]}">{HABIT[x["state"]]}</span>' if x and x["state"] in ("quiet", "busy") else ""
        last = max((t for f in mine if (t := f["stages"]["fetch"]["time"]) and t <= rep["now"][11:16]), default="")
        detail_last = f"<span class=dim>Last file arrived at {last}</span>" if last else ""
        chart = f'<span class=dim>{e(x["text"])}</span>{odd}{hour_chart(mine, hours)}' if x else ""
        detail = "One common cause" if len(groups) == 1 and all(f.get("group") for f in wrong) else ", ".join(f"{n} {LABEL[k].lower()}" for k, n in counts.items())
        h.append(f'<button class="card {"bad" if wrong else "good"}" data-open="{e(s)}" aria-haspopup=dialog><span class="tag {status}">{LABEL[status]}</span>'
                 f'<h3>{e(s)}</h3><span>{text}</span><span class=dim>{detail}</span>{detail_last}{chart}{phases(mine)}<u>Show files</u></button>')
        tags = "".join(f'<span class="tag {k}">{n} {LABEL[k].lower()}</span>' for k, n in counts.items())
        w = [f'<div class=top>{tags}</div><div class=dim>Goes to: {e(", ".join(dict.fromkeys(f["destination"] for f in mine)))}. Owner: {e(", ".join(dict.fromkeys(f["owner"] for f in mine)))}</div>']
        w.append("<h3 class=part>Phases</h3>" + phases(mine, True))
        if wrong:
            w.append("<h3 class=part>What to fix</h3>")
            w += [group_box(g) for g in groups] + [problem_box(f) for f in wrong if not f.get("group")]
        if x:
            learned = f'<div class=dim>{e(x["learned"])}. The pattern adjusts itself as more days pass.</div>' if x["normal"] else ""
            w.append(f'<h3 class=part>Traffic pattern</h3><div>{e(x["text"])}</div>{learned}<p><span class="tag {x["state"]}">{HABIT[x["state"]]}</span> {e(x["note"])}</p>' + hour_chart(mine, hours, True, x["normal"]))
        w.append("<h3 class=part>Files and their phases</h3>")
        if len(mine) > ROWS:  # a busy source can have hundreds
            w.append(f"<div class=dim>Showing {ROWS} of {len(mine)} files: problems first, then the newest.</div>")
            mine = sorted(wrong, key=lambda f: f["due"], reverse=True)[:ROWS - 5] + sorted((f for f in mine if not f.get("reason")), key=lambda f: (f["status"] != "waiting", f["due"]), reverse=True)
        w += [file_row(f) for f in mine[:ROWS]]
        windows.append((s, s, "".join(w)))
    h.append("</div>")
    extra = []
    if live and live["alerts"]:
        extra.append(("Latest alerts", "".join(f'<div class=row style="grid-template-columns:52px 1fr"><b>{e(a["time"])}</b><div>{e(a["text"])}</div></div>' for a in reversed(live["alerts"][-8:]))))
    if rep["unexpected"]:
        extra.append((f'Files we did not expect ({len(rep["unexpected"])})', "<p>" + "<br>".join(e(k) for k in rep["unexpected"]) + "</p>"))
    if extra:
        h.append("<div class=more>" + "".join(f'<button class=btn data-open="#{i}" aria-haspopup=dialog>{name}</button>' for i, (name, _) in enumerate(extra)) + "</div>")
        windows += [(f"#{i}", name, text) for i, (name, text) in enumerate(extra)]
    if rep.get("traffic"):
        top = max(max(t["max_per_min"], *t["bars"]) for t in rep["traffic"])
        h.append("<h2>File traffic</h2><p class=dim>Files per minute from each feed. All charts use the same scale.</p><div class=feeds>")
        for t in rep["traffic"]:
            tag = "on_time" if t["state"] == "ok" else t["state"]
            step = f'<p><b>Next step:</b> {e(t["next_step"])}</p>' if t["next_step"] else ""
            h.append(f'<section class=feed><span class="tag {tag}">{TRAFFIC[t["state"]]}</span><h3>{e(t["name"])}</h3>{feed_chart(t, top)}'
                     f'<p>{e(t["text"])}</p>{step}<div class=dim>{t["total"]} files today, {t["waiting"]} waiting for the processor</div></section>')
        h.append("</div>")
    h += [f'<div data-win="{e(key)}" data-title="{e(name)}" hidden>{text}</div>' for key, name, text in windows]
    h.append("</main><footer class='w dim'>Rules decide every status. AI only explains it.</footer>"
             "<dialog id=win aria-labelledby=name><div class=bar1><h2 id=name></h2><button class=btn id=close>Close</button></div><div id=body tabindex=0></div></dialog>"
             + SCRIPT.replace("EVERY", str(int(refresh or 0))) + "</body></html>")
    return "\n".join(x for x in h if x)
