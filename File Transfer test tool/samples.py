"""Decides what one test file looks like: which copies land in S3, and which log lines the jobs write.
Nothing is sent from here. All contents are made up."""
import random
from datetime import datetime, timedelta, timezone

# What can happen to a file, and how the page calls it
LABEL = {"ok": "On time", "late": "Late", "gone": "Not there", "job": "Not there, no logs", "empty": "Empty", "login": "Login refused",
         "bad_content": "Rejected by the processor", "push_error": "Not delivered"}
# What a source can do from now on: (name, what happens, the status the monitor must show)
LIVE = {"gone": ("Stop new files", "The source sends nothing. The fetch job logs \"No such file\".", "missing"),
        "job": ("Stop the fetch job", "No new files and no log lines.", "missing"),
        "late": ("Files come late", "Each new file arrives about 3 minutes late.", "late"),
        "empty": ("Files come empty", "Each new file has 0 bytes.", "failed"),
        "login": ("Login refused", "The source refuses the login of the fetch job.", "failed"),
        "bad_content": ("Processing fails", "The files arrive, but the processor rejects them.", "failed"),
        "push_error": ("Delivery fails", "The files are processed, but the destination refuses them.", "failed")}
ROWS = {"Payroll": "E{n:05},AED,{v}.00,2026-12", "Bank": "TXN{n:07},ACC{m:04},{v}.50,CREDIT", "Store sales": '{{"shop":{m},"receipt":{n},"total":{v}}}',
        "Warehouse": "SKU{m:05},IN,{v},BIN-{n}", "Web orders": '{{"order":{n},"customer":"C{m:05}","total":{v}}}',
        "Suppliers": '<item id="{n}"><supplier>S{m:03}</supplier><price>{v}</price></item>', "Card payments": "TX{n:08},SHOP{m:03},{v},APPROVED"}
MIN, SEC = timedelta(minutes=1), timedelta(seconds=1)


def slug(source):
    return source.lower().replace(" ", "-")


def body(source, size):
    """Made-up rows, exactly as long as the logs say."""
    rows, length, n = [], 0, 1
    line = ROWS.get(source, "{n},{m},{v}")
    while True:
        row = line.format(n=n, m=n * 37 % 997, v=n * 131 % 4999) + "\n"
        if length + len(row) > size:
            return ("".join(rows) + " " * (size - length)).encode()
        rows.append(row)
        length, n = length + len(row), n + 1


def due(f, day, tz):
    h, m = map(int, f["due"].split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=tz)


def deadline(f, day, tz):
    return due(f, day, tz) + f["grace_min"] * MIN


def dated(name, day):
    return name.replace("{date}", f"{day:%Y%m%d}")


def quick(f):
    """A feed that sends files all day moves in seconds. A daily file takes minutes."""
    return f["grace_min"] <= 2


def arrival(f, day, tz):
    """The moment this file arrives when nothing is wrong."""
    rnd = random.Random(f"arrival {day}{f['id']}")
    before = rnd.randint(5, 50) * SEC if quick(f) else rnd.randint(2, 20) * MIN + rnd.randint(0, 59) * SEC
    return max(due(f, day, tz) - before, datetime(day.year, day.month, day.day, tzinfo=tz) + 5 * SEC)


def late_at(f, day, tz):
    """When it arrives if its source is late: after the monitor has called it missing."""
    return deadline(f, day, tz) + (2 * MIN if quick(f) else 15 * MIN)


def names_of(f, day):
    """Every name this file can have in S3 and in today's logs."""
    return {dated(f["input"], day), *(dated(o, day) for o in f["outputs"])}


def keys_of(f, day):
    return {f"{slug(f['source'])}/{day}/{folder}/{n}" for n in names_of(f, day) for folder in ("inbound", "outbound")}


def log(t, f, stage, event, file, message, **extra):
    return t, "log", {"@timestamp": t.astimezone(timezone.utc).isoformat(), "source": f["source"], "stage": stage, "event": event,
                      "level": "ERROR" if event == "error" else "INFO", "file": file, "message": message, **extra}


def put(t, f, day, folder, name, size):
    return t, "file", (f"{slug(f['source'])}/{day}/{folder}/{name}", f["source"], size)


def records(f, day, tz, what="ok", at=None):
    """Everything that happens to one file today, as [(time, "file" or "log", data)] in time order.
    `at` is the moment a late file arrives."""
    rnd, fast = random.Random(f"{day}{f['id']}"), quick(f)
    name, size = dated(f["input"], day), int(f["min_kb"] * 1024 * rnd.uniform(2, 4))
    t = arrival(f, day, tz)
    if what == "job":
        return []
    message = "SFTP login failed: Permission denied (publickey)" if what == "login" else "No such file on source: " + name
    tries = [log(t + i * (MIN if fast else 10 * MIN), f, "fetch", "error", name, message) for i in range(3)]
    if what in ("gone", "login"):
        return tries
    late = what == "late"
    if late:
        t = at
    if what == "empty":
        size = 0
    out = [x for x in tries if late and x[0] < at]  # the fetch job looked for it before it came
    out += [put(t, f, day, "inbound", name, size), log(t, f, "fetch", "success", name, "Downloaded to S3", bytes=size)]
    if what == "empty":
        return out
    t += 2 * SEC if late or fast else MIN
    out.append(log(t, f, "process", "start", name, "Processing started"))
    t += 4 * SEC if late else rnd.randint(4, 15) * SEC if fast else rnd.randint(1, f["process_max_min"] - 3) * MIN
    if what == "bad_content":
        return [*out, log(t, f, "process", "error", name, "Row 4182: expected 12 columns, found 11")]
    outs = [dated(o, day) for o in f["outputs"]]
    sizes = [int(size * rnd.uniform(.5, .9) / len(outs)) for _ in outs]
    out += [put(t, f, day, "outbound", o, s) for o, s in zip(outs, sizes)]
    out.append(log(t, f, "process", "success", name, f"Created {len(outs)} file(s)", outputs=outs))
    for o, s in zip(outs, sizes):
        p = t + (6 * SEC if late else rnd.randint(3, 12) * SEC if fast else rnd.randint(1, f["push_max_min"] - 2) * MIN)
        out.append(log(p, f, "push", "error", o, "SFTP connection refused by destination") if what == "push_error" else
                   log(p, f, "push", "success", o, "Uploaded to destination", bytes=s))
    return sorted(out, key=lambda x: x[0])


def visible(f, day, tz, what):
    """From when the monitor can see this problem."""
    if what in ("gone", "job", "login"):
        return deadline(f, day, tz)
    if what == "late":
        return late_at(f, day, tz)
    return records(f, day, tz, what)[-1][0]


def heartbeats(start, end, midnight):
    """The log shipper reports every 5 minutes, which shows the monitor that log delivery itself works."""
    out, t = [], midnight
    while t <= end:
        if t > start:
            out.append({"@timestamp": t.astimezone(timezone.utc).isoformat(), "source": "Log shipper", "stage": "monitor", "event": "heartbeat", "level": "INFO", "message": "Log delivery works"})
        t += 5 * MIN
    return out


# Ready-made scenarios: {source: what it does from now on}
CASES = {"normal": ("Normal day", "Every file arrives on time.", {}),
         "easy": ("Easy", "Card payments stops sending files.", {"Card payments": "gone"}),
         "medium": ("Medium", "Web orders come late and Warehouse files come empty.", {"Web orders": "late", "Warehouse": "empty"}),
         "hard": ("Hard", "Web orders refuses the login, so all its new files fail for one cause.", {"Web orders": "login"}),
         "busy": ("Busy day", "Five sources have a different problem at the same time.",
                  {"Card payments": "push_error", "Web orders": "login", "Warehouse": "empty", "Bank": "late", "Store sales": "bad_content"})}
