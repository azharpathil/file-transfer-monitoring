"""Reads S3 and Elastic. Read-only: nothing here writes, moves or deletes."""
import base64, json, os, ssl, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:  # readers for the log lines of one real system; they are not part of the public code
    from guessed_logs import read_guessed
    from puller import read_message
except ImportError:
    read_guessed = read_message = None


def read_s3(cfg, day):
    import boto3  # only needed for real data: pip install boto3
    c = cfg["s3"]
    client = boto3.client("s3", region_name=c["region"] or None, endpoint_url=c["endpoint_url"] or None)
    start = _midnight(cfg, day) - timedelta(days=1)
    out = []
    for kind in ("inbound", "outbound"):
        prefixes, since = c[kind + "_prefix"], start
        if isinstance(prefixes, str):
            prefixes = [prefixes]
        if any("{date-}" in p for p in prefixes):
            # Dated folders, e.g. "sales/{date-}/". A server on UTC still uses yesterday's folder after our midnight,
            # so look in both, but keep only what was uploaded today.
            prefixes = [p.replace("{date-}", str(d)) for p in prefixes for d in (day - timedelta(days=1), day)]
            since = start + timedelta(days=1)
        for p in prefixes:
            for page in client.get_paginator("list_objects_v2").paginate(Bucket=c["bucket"], Prefix=p):
                for o in page.get("Contents", []):
                    if o["LastModified"] >= since and not o["Key"].endswith("/"):
                        # Processed files can have one folder per customer; keep it when asked to.
                        name = o["Key"][len(p):] if kind == "outbound" and c.get("keep_folders") else o["Key"].split("/")[-1]
                        out.append({"key": f"{kind}/{name}", "size": o["Size"], "last_modified": o["LastModified"].isoformat()})
    return out


def read_elastic(cfg, day, arrivals_only=False):
    """Reads the day's logs, page by page. The API key comes from the ELASTIC_API_KEY variable, never from a file."""
    c, F = cfg["elastic"], cfg["elastic"]["fields"]
    start = _midnight(cfg, day)
    query = [{"range": {F["time"]: {"gte": start.isoformat(), "lt": (start + timedelta(days=1)).isoformat()}}}]
    if arrivals_only and not c.get("puller_messages"):  # text lines have no such fields, so those are all read
        query += [{"match": {F[k]: v}} for k, v in (("stage", c["stage_values"]["fetch"]), ("event", c["event_values"]["success"]))]
    pit = _call(c, "POST", f"/{c['index']}/_pit?keep_alive=2m")["id"]
    out, after = [], None
    try:
        while True:
            body = {"size": 5000, "pit": {"id": pit, "keep_alive": "2m"}, "_source": list(F.values()), "sort": [{F["time"]: "asc"}],
                    "query": {"bool": {"filter": query}}}
            if after:
                body["search_after"] = after
            res = _call(c, "POST", "/_search", body)
            if res.get("timed_out") or res.get("_shards", {}).get("failed"):
                raise OSError("Elastic returned only part of the logs")
            hits, pit = res["hits"]["hits"], res.get("pit_id", pit)
            out += [_log(c, h["_source"]) for h in hits]
            if len(hits) < 5000:
                return out
            after = hits[-1]["sort"]
    finally:
        try:
            _call(c, "DELETE", "/_pit", {"id": pit})  # closes our search session only
        except OSError:
            pass


def _log(c, src):
    def get(name):
        path = c["fields"][name]
        if path in src:
            return src[path]
        v = src
        for part in path.split("."):
            v = v.get(part) if isinstance(v, dict) else None
        return v
    stages = {str(v): k for k, v in c["stage_values"].items()}
    events = {str(v): k for k, v in c["event_values"].items()}
    file = get("file")
    size = get("bytes")
    text = str(get("message") or "")
    if (c.get("puller_messages") or c.get("guessed_messages")) and not read_message:
        raise RuntimeError("puller_messages and guessed_messages need puller.py and guessed_logs.py")
    found = (c.get("puller_messages") and read_message(text)) or (c.get("guessed_messages") and read_guessed(text))
    if found:
        return {"@timestamp": get("time"), "bytes": None, **found}
    return {"@timestamp": get("time"), "stage": stages.get(str(get("stage"))), "event": events.get(str(get("event"))),
            "file": str(file).replace("\\", "/").split("/")[-1] if file else None, "message": str(get("message") or ""),
            "bytes": int(size) if size is not None else None}


def _call(c, method, path, body=None):
    headers = {"Content-Type": "application/json"}
    if os.environ.get("ELASTIC_API_KEY"):
        headers["Authorization"] = "ApiKey " + os.environ["ELASTIC_API_KEY"]
    req = urllib.request.Request(c["url"].rstrip("/") + path, json.dumps(body).encode() if body else None, headers, method=method)
    handlers = [urllib.request.ProxyHandler({})]
    if c["url"].startswith("https"):
        handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=c["ca_file"] or None)))
    with urllib.request.build_opener(*handlers).open(req, timeout=60) as r:
        return json.load(r)


def _midnight(cfg, day):
    return datetime(day.year, day.month, day.day, tzinfo=timezone(timedelta(hours=cfg["utc_offset_hours"])))


def read_all(cfg, day):
    """Returns (s3, logs, errors). A source that cannot be read is None, which the rules report as Unknown."""
    out, errors = {}, []
    # Logs first: a file named in a success log is then already in the S3 list we read next.
    for name, fn in (("Elastic", read_elastic), ("S3", read_s3)):
        try:
            out[name] = fn(cfg, day)
        except Exception as e:  # any failure means "no evidence"; it is shown and alerted, never hidden
            out[name] = None
            errors.append(f"{name}: {type(e).__name__}: {e}")
    if cfg.get("arrival_from_logs") and out["S3"] and out["Elastic"] is not None:
        times = log_times(out["Elastic"])
        # A received file counts from the moment its log line is there
        out["S3"] = [o | {"last_modified": times.get(o["key"], o["last_modified"])} for o in out["S3"] if o["key"] in times or not o["key"].startswith("inbound/")]
    return out["S3"], out["Elastic"], errors


def log_times(logs):
    """When each received file arrived, as the fetch job logged it. S3 only knows when its copy was saved."""
    return {"inbound/" + l["file"]: l["@timestamp"] for l in logs if l.get("file") and l["stage"] == "fetch" and l["event"] == "success"}
