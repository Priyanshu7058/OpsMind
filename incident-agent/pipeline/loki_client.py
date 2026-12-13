"""Fetch log lines from Loki for a time window (standard library only)."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple

LOKI_URL = os.getenv("LOKI_URL", "http://localhost:3100")
PAGE_SIZE = 5000  # Loki returns at most this many lines per request by default

Entry = namedtuple("Entry", "ts_ns service level line")


def fetch_logs(start_ns, end_ns, query='{service_name=~".+"}', base_url=None):
    """Return every log line between start_ns and end_ns, oldest first."""
    base_url = base_url or LOKI_URL
    entries = []
    cursor = start_ns
    while True:
        params = urllib.parse.urlencode({
            "query": query,
            "start": cursor,
            "end": end_ns,
            "limit": PAGE_SIZE,
            "direction": "forward",
        })
        url = "%s/loki/api/v1/query_range?%s" % (base_url, params)
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                data = json.load(response)
        except urllib.error.URLError as exc:
            raise SystemExit(
                "Cannot reach Loki at %s (%s). Is 'docker compose up' running, and is port 3100 "
                "published? Set LOKI_URL to use another address." % (base_url, exc)
            )

        page = []
        for stream in data["data"]["result"]:
            labels = stream["stream"]
            service = labels.get("service_name", "unknown")
            level = (labels.get("detected_level") or labels.get("severity_text")
                     or labels.get("level") or "unknown")
            for ts, line in stream["values"]:
                page.append(Entry(int(ts), service, level.upper(), line))

        entries.extend(page)
        if len(page) < PAGE_SIZE:
            break
        cursor = max(e.ts_ns for e in page) + 1  # next page starts just after the last line seen

    entries.sort(key=lambda e: e.ts_ns)
    return entries
