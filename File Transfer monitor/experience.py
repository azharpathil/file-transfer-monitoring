"""Learns the normal traffic of each source from its own past days. This is simple statistics, not the AI model.

Every check saves how many files arrived in each hour today. After enough days, the middle value of the past days
is the normal level for that hour. Today is compared with it. It never changes a file's status.
"""
import json, os
from datetime import date, timedelta
from pathlib import Path
from statistics import median

NEED, KEEP = 7, 60  # days before a pattern is trusted, and days remembered


def arrival_hour(hour, due):
    """A file that is due just after midnight can arrive just before it. It still belongs to the first hour of its day."""
    return 0 if hour == 23 and due.startswith("00") else hour


def hour_of(f):
    """The hour a file arrived, or the hour it was due if it did not arrive."""
    return arrival_hour(int((f["stages"]["fetch"]["time"] or f["due"])[:2]), f["due"])


def remember(memory, rep, day, now):
    """Saves today's arrivals per hour. Repeating a check replaces today's numbers, so nothing is counted twice."""
    if not rep["s3_ok"]:
        return  # nothing was seen, which is not the same as no files
    soon = now + timedelta(minutes=6)
    until = 24 if soon.date() > day else soon.hour  # only finished hours are used for learning
    for s in {f["source"] for f in rep["files"]}:
        hours = [0] * 24
        for f in rep["files"]:
            if f["source"] == s and f["stages"]["fetch"]["time"]:
                hours[hour_of(f)] += 1
        days = memory.setdefault(s, {})
        days[str(day)] = {"hours": hours, "until": until}
        for old in sorted(days)[:-KEEP]:
            del days[old]


def normal_hour(values):
    """(lowest normal, middle, highest normal). One bad day in the past does not move these."""
    v = sorted(values)
    mid = median(v)
    spread = 6 * median(abs(x - mid) for x in v)
    trim = 1 if len(v) >= 5 else 0
    low, high = min(mid - spread, v[trim]), max(mid + spread, v[-1 - trim])
    return max(0, low - .1 * mid), mid, high + .1 * mid


def describe(mids):
    """Puts the learned pattern into words."""
    n = lambda x: f"{x:.0f}"
    total, top = sum(mids), max(mids)
    on = [h for h, m in enumerate(mids) if m > 0]
    if not on:
        return "Normally no files"
    peak = mids.index(top)
    around = sum(mids[max(0, peak - 1): peak + 2])
    if total <= 3:
        return f"About {n(total)} file{'s' if total > 1.5 else ''} a day, between {on[0]:02}:00 and {(on[-1] + 1) % 24:02}:00"
    if around >= .8 * total:
        return f"One burst of about {n(around)} files around {peak:02}:00"
    usual = median(mids[h] for h in on)
    when = "all day" if len(on) >= .9 * len(mids) else f"mostly from {on[-1] if len(on) == 1 else next(h for h in on if mids[h] >= usual * .6):02}:00"
    if top <= 2 * usual and min(mids[h] for h in on) >= .5 * usual or when != "all day":
        return f"About {n(usual)} file{'s' if usual > 1 else ''} an hour, {when}"
    return f"From {n(min(mids[h] for h in on))} an hour at the quietest to {n(top)} an hour around {peak:02}:00"


def compare(memory, day, now, need=NEED):
    """What was learned for each source, and how today differs from it."""
    out = {}
    for s, days in memory.items():
        past = {d: x for d, x in days.items() if d < str(day)}
        weekend = day.weekday() >= 5
        same = [x for d, x in past.items() if (date.fromisoformat(d).weekday() >= 5) == weekend]
        use, kind = (same, "weekend days" if weekend else "weekdays") if len(same) >= need else (list(past.values()), "days")
        r = out[s] = {"days": len(use), "need": need, "normal": None, "state": "learning", "note": "",
                      "text": f"Still learning: {len(use)} of {need} days seen"}
        today = days.get(str(day))
        if len(use) < need or not today:
            continue
        normal = []
        for h in range(24):
            seen = [x["hours"][h] for x in use if x["until"] > h]
            normal.append(normal_hour(seen) if len(seen) >= need else None)
        while normal and normal[-1] is None:
            normal.pop()
        if not normal or None in normal:
            continue
        r.update(normal=normal, state="ok", text=describe([m for _, m, _ in normal]), learned=f"Learned from {len(use)} past {kind}")
        odd = []
        for h in range(min(now.hour, len(normal))):  # finished hours only
            low, mid, high = normal[h]
            got = today["hours"][h]
            if not low <= got <= high and (got == 0 or abs(got - mid) >= 2):  # one file more or less is not news
                odd.append((h, "quiet" if got < low else "busy"))
        if odd:
            # Tell the biggest difference, with the hours next to it that differ the same way
            h, kind = max(odd, key=lambda x: abs(today["hours"][x[0]] - normal[x[0]][1]))
            run = [h]
            for step in (-1, 1):
                k = h + step
                while (k, kind) in odd:
                    run.append(k)
                    k += step
            a, b = min(run), max(run) + 1
            got, usual = sum(today["hours"][a:b]), sum(m for _, m, _ in normal[a:b])
            r.update(state=kind, note=f"{got} file{'' if got == 1 else 's'} arrived from {a:02}:00 to {b % 24:02}:00; normally about {usual:.0f}.")
    return out


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:  # keep the damaged file for a person to look at, and start again
        os.replace(path, str(path) + ".damaged")
        return {}
