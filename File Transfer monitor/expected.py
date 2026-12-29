"""The files we expect each day. Reads the "files" list in config.json.

A daily file has one "due" time. A file that comes many times a day has {time} in its name and one of these:
  "every_min": 10, "from": "09:00", "to": "21:45"     one file every 10 minutes
  "from": "10:00", "every_min": 0.5, "count": 40      a burst of 40 files
  "per_hour": [5, 5, ... 24 numbers]                  so many files in each hour of the day
"""


def minutes(text):
    h, m = map(int, text.split(":"))
    return h * 60 + m


def times(f):
    """Minutes after midnight at which this file is due."""
    if "per_hour" in f:
        return [h * 60 + i * 60 // n for h, n in enumerate(f["per_hour"]) for i in range(n)]
    start, step = minutes(f["from"]), f["every_min"]
    n = f.get("count") or int((minutes(f["to"]) - start) // step) + 1
    return [int(start + i * step) for i in range(n)]


def expand(files):
    """One entry per file, each with its own due time."""
    out = []
    for f in files:
        if "due" in f:
            out.append(f)
            continue
        base = {k: v for k, v in f.items() if k not in ("every_min", "from", "to", "count", "per_hour")}
        seen = {}
        for m in times(f):
            seen[m] = seen.get(m, 0) + 1
            t = f"{m // 60:02}{m % 60:02}" + (f"_{seen[m]}" if seen[m] > 1 else "")  # several in the same minute
            out.append(base | {"id": f"{f['id']}_{t}", "input": f["input"].replace("{time}", t),
                               "outputs": [o.replace("{time}", t) for o in f["outputs"]], "due": f"{m // 60:02}:{m % 60:02}"})
    ids = [f["id"] for f in out]
    if len(ids) != len(set(ids)):
        raise ValueError("config.json: two files have the same id")
    return out
