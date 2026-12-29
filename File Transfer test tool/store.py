"""Writes the test files to S3 and the logs to Elastic. It refuses any address that is not a local test service."""
import hashlib, json, os, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from samples import body

BUCKET, INDEX = "demo-files", "demo-logs"
S3_URL, ES_URL = os.environ.get("S3_URL", "http://s3:8333"), os.environ.get("ES_URL", "http://elasticsearch:9200")
LOCAL = ("s3", "elasticsearch", "localhost", "127.0.0.1")
KEYWORDS = ("source", "level", "stage", "event", "file", "outputs")


class Store:
    def __init__(self):
        for url in (S3_URL, ES_URL):
            if urllib.parse.urlparse(url).hostname not in LOCAL:
                raise SystemExit(f"This tool only writes to the test services, not to {url}")
        import boto3
        from botocore.config import Config
        self.s3 = boto3.client("s3", endpoint_url=S3_URL, region_name="us-east-1", aws_access_key_id=os.environ["S3_KEY"], aws_secret_access_key=os.environ["S3_SECRET"],
                               config=Config(max_pool_connections=16, connect_timeout=5))

    def es(self, method, path, data=None, kind="application/json", ok=()):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(ES_URL + path, raw, {"Content-Type": kind}, method=method)
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=60) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as x:
            if x.code in ok:
                return {}
            raise RuntimeError(f"Elastic answered {x.code}: {x.read()[:300].decode('utf-8', 'replace')}")

    def start_empty(self):
        """Removes every earlier test file and log, and makes the bucket and the index."""
        self.es("DELETE", "/" + INDEX, ok=(404,))
        self.es("PUT", "/" + INDEX, {"settings": {"number_of_replicas": 0}, "mappings": {"properties": {
            "@timestamp": {"type": "date"}, "message": {"type": "text"}, "bytes": {"type": "long"}, **{k: {"type": "keyword"} for k in KEYWORDS}}}})
        if BUCKET not in [b["Name"] for b in self.s3.list_buckets()["Buckets"]]:
            self.s3.create_bucket(Bucket=BUCKET)
        self.remove([o["Key"] for p in self.s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET) for o in p.get("Contents", [])])

    def logs_since(self, t):
        return self.es("POST", f"/{INDEX}/_count", {"query": {"range": {"@timestamp": {"gte": t.isoformat()}}}}, ok=(404,)).get("count", 0)

    def remove(self, keys):
        with ThreadPoolExecutor(16) as pool:
            list(pool.map(lambda k: self.s3.delete_object(Bucket=BUCKET, Key=k), keys))

    def remove_days_before(self, day):
        old = [o["Key"] for p in self.s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET) for o in p.get("Contents", []) if o["Key"].split("/")[1] < str(day)]
        self.remove(old)

    def forget(self, names, since):
        """Removes today's logs of these files."""
        self.es("POST", f"/{INDEX}/_delete_by_query?refresh=true&conflicts=proceed",
                {"query": {"bool": {"filter": [{"terms": {"file": sorted(names)}}, {"range": {"@timestamp": {"gte": since.isoformat()}}}]}}})

    def save_files(self, files, progress=lambda n: None):
        with ThreadPoolExecutor(16) as pool:
            for n, _ in enumerate(pool.map(lambda f: self.s3.put_object(Bucket=BUCKET, Key=f[0], Body=body(f[1], f[2])), files), 1):
                progress(n)

    def save_logs(self, logs, refresh=True):
        for i in range(0, len(logs), 2000):
            lines = []
            for d in logs[i:i + 2000]:
                text = json.dumps(d)
                # The same line always has the same id, so writing it twice does not double it
                lines += [json.dumps({"index": {"_id": hashlib.sha1(text.encode()).hexdigest()}}), text]
            if self.es("POST", f"/{INDEX}/_bulk", ("\n".join(lines) + "\n").encode(), "application/x-ndjson").get("errors"):
                raise RuntimeError("Elastic refused some log lines")
        if logs and refresh:
            self.es("POST", f"/{INDEX}/_refresh")
