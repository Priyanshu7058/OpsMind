"""Turn thousands of raw log lines into a short list of patterns, and show what changed.

Example (run from the project folder, after:  pip install -r pipeline/requirements.txt):
  python pipeline/log_clusters.py --last 120                      # last 2 minutes vs the 5 minutes before
  python pipeline/log_clusters.py --start 2026-12-14T10:00:00Z --end 2026-12-14T10:03:00Z
  python pipeline/log_clusters.py --last 120 --json               # machine-readable, for the agent
"""
import argparse
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone

from drain3 import TemplateMiner
from drain3.masking import MaskingInstruction
from drain3.template_miner_config import TemplateMinerConfig

import loki_client

# Show patterns that changed first. Within a group, the busiest pattern comes first.
CHANGE_ORDER = {"NEW": 0, "UP": 1, "GONE": 2, "DOWN": 3, "STABLE": 4}


def make_miner():
    config = TemplateMinerConfig()
    config.profiling_enabled = False
    config.drain_sim_th = 0.5
    # Replace values that differ on every line, so identical events get the same pattern
    config.masking_instructions = [
        MaskingInstruction(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "IP"),  # 172.18.0.2 (must come before NUM)
        MaskingInstruction(r"\b[0-9a-f]{32}\b", "ID"),         # trace ids
        MaskingInstruction(r"\b[0-9a-f]{16}\b", "ID"),         # span ids
        MaskingInstruction(r"\b\d+\.\d+(?:ms|s)?\b", "NUM"),   # 1.5s, 125.20, 1.1
        MaskingInstruction(r"\b\d+(?= ms\b)", "NUM"),          # 124 ms
    ]
    return TemplateMiner(config=config)


def classify(base_count, inc_count, base_secs, inc_secs, min_count=5):
    """Say how a pattern's rate in the incident window compares with the baseline window."""
    if inc_count == 0:
        return "GONE" if base_count >= min_count else None  # ignore rare patterns that went quiet
    if base_count == 0:
        return "NEW"
    ratio = (inc_count / inc_secs) / (base_count / base_secs)
    if ratio >= 3:
        return "UP"
    if ratio <= 1 / 3:
        return "DOWN"
    return "STABLE"


def analyse(baseline, incident, base_secs, inc_secs):
    """Cluster all lines, then count each pattern in the baseline and in the incident window."""
    miner = make_miner()
    stats = {}

    def feed(entries, window):
        for e in entries:
            text = " ".join(e.line.split())  # one line, single spaces
            cluster_id = miner.add_log_message(text)["cluster_id"]
            s = stats.setdefault(cluster_id, {
                "baseline": 0, "incident": 0, "services": set(), "levels": Counter(),
                "first_seen_ns": None, "last_seen_ns": None, "first_example": None, "last_example": None,
            })
            s[window] += 1
            s["services"].add(e.service)
            s["levels"][e.level] += 1
            if window == "incident":
                if s["first_seen_ns"] is None:
                    s["first_seen_ns"], s["first_example"] = e.ts_ns, text
                s["last_seen_ns"], s["last_example"] = e.ts_ns, text

    feed(baseline, "baseline")  # baseline first, so its patterns settle before the incident lines arrive
    feed(incident, "incident")

    templates = {c.cluster_id: c.get_template() for c in miner.drain.clusters}
    results = []
    for cluster_id, s in stats.items():
        change = classify(s["baseline"], s["incident"], base_secs, inc_secs)
        if change is None:
            continue
        results.append({
            "pattern_id": cluster_id,
            "template": templates[cluster_id],
            "change": change,
            "baseline_count": s["baseline"],
            "incident_count": s["incident"],
            "services": sorted(s["services"]),
            "levels": dict(s["levels"]),
            "first_seen": iso(s["first_seen_ns"]),
            "last_seen": iso(s["last_seen_ns"]),
            "first_example": s["first_example"],
            "last_example": s["last_example"],
        })
    results.sort(key=lambda r: (CHANGE_ORDER[r["change"]], -r["incident_count"], -r["baseline_count"]))
    return results


def iso(ns):
    if ns is None:
        return None
    return datetime.fromtimestamp(ns / 1e9, tz=timezone.utc).isoformat(timespec="seconds")


def parse_time(text):
    dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def print_report(report):
    w, b = report["incident_window"], report["baseline_window"]
    print("Incident window: %s to %s (%ds, %d log lines)" % (w["start"], w["end"], w["seconds"], w["lines"]))
    print("Baseline window: %s to %s (%ds, %d log lines)" % (b["start"], b["end"], b["seconds"], b["lines"]))
    print("Patterns shown: %d (rare patterns that went quiet are hidden)\n" % len(report["patterns"]))
    print("%-3s %-7s %-12s %-9s %-9s %s" % ("ID", "CHANGE", "BASE>INCID", "SERVICE", "LEVEL", "PATTERN"))
    for p in report["patterns"]:
        counts = "%d>%d" % (p["baseline_count"], p["incident_count"])
        service = ",".join(p["services"])[:9]
        level = max(p["levels"], key=p["levels"].get) if p["levels"] else "-"
        print("%-3d %-7s %-12s %-9s %-9s %s" % (p["pattern_id"], p["change"], counts, service, level[:9], p["template"][:90]))
    print("\nExamples for patterns that are NEW or UP:")
    for p in report["patterns"]:
        if p["change"] in ("NEW", "UP") and p["first_example"]:
            print("  [%d] first: %s" % (p["pattern_id"], p["first_example"][:140]))
            if p["last_example"] != p["first_example"]:
                print("      last:  %s" % p["last_example"][:140])


def main():
    parser = argparse.ArgumentParser(description="Cluster logs from Loki into patterns and compare with a baseline.")
    parser.add_argument("--last", type=int, help="incident window = the last N seconds")
    parser.add_argument("--start", help="incident window start (ISO 8601, UTC)")
    parser.add_argument("--end", help="incident window end (ISO 8601, UTC); default: now")
    parser.add_argument("--baseline-seconds", type=int, default=300,
                        help="how many seconds before the incident window to use as the baseline")
    parser.add_argument("--query", default='{service_name=~".+"}', help="LogQL stream selector")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    args = parser.parse_args()

    now = datetime.now(timezone.utc)
    if args.last:
        end, start = now, datetime.fromtimestamp(now.timestamp() - args.last, tz=timezone.utc)
    elif args.start:
        start = parse_time(args.start)
        end = parse_time(args.end) if args.end else now
    else:
        parser.error("give either --last N or --start (and optionally --end)")

    start_ns, end_ns = int(start.timestamp() * 1e9), int(end.timestamp() * 1e9)
    base_start_ns = start_ns - args.baseline_seconds * 10**9
    inc_secs = max(1, round((end_ns - start_ns) / 1e9))

    baseline = loki_client.fetch_logs(base_start_ns, start_ns - 1, args.query)
    incident = loki_client.fetch_logs(start_ns, end_ns, args.query)

    report = {
        "incident_window": {"start": iso(start_ns), "end": iso(end_ns), "seconds": inc_secs, "lines": len(incident)},
        "baseline_window": {"start": iso(base_start_ns), "end": iso(start_ns), "seconds": args.baseline_seconds,
                            "lines": len(baseline)},
        "patterns": analyse(baseline, incident, args.baseline_seconds, inc_secs),
    }
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)


if __name__ == "__main__":
    sys.exit(main())
