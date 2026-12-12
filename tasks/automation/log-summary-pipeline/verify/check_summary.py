import json
import math
import os
from collections import defaultdict
from pathlib import Path

workspace = Path(os.environ["BENCH_WORKSPACE"])
fixture = Path(os.environ["BENCH_TASK_DIR"]) / "fixture" / "logs" / "app.jsonl"
summary = json.loads((workspace / "output" / "summary.json").read_text(encoding="utf-8"))
latencies = defaultdict(list)
for line in fixture.read_text(encoding="utf-8").splitlines():
    record = json.loads(line)
    latencies[record["service"]].append(record["latency_ms"])

actual = summary["p95_latency_ms_by_service"]
if actual.keys() != latencies.keys():
    raise SystemExit("Unexpected service keys in latency summary")
for service, values in latencies.items():
    expected = sorted(values)[math.ceil(0.95 * len(values)) - 1]
    if not math.isclose(actual[service], expected, abs_tol=0.01):
        raise SystemExit(f"Incorrect p95 for {service}")
