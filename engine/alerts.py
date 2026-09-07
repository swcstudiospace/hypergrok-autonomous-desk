"""Operator alerts and metrics. Stdlib only; a missing webhook is not an error.

Set HYPERGROK_ALERT_WEBHOOK to a Slack, Discord or generic JSON webhook URL and
the desk posts halts, unknown send results and repeated unavailable reads. The
message is plain text with a UTC time and the desk root; it never carries a key,
an address or a full ticket. Metrics are written as a Prometheus text file the
supervising cycle or a node exporter can read.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import urllib.error
import urllib.request

WEBHOOK_ENV = "HYPERGROK_ALERT_WEBHOOK"
METRICS_FILE = "metrics.prom"
ALERT_LOG = "alerts.jsonl"


def send(desk_root: str, kind: str, detail: str) -> bool:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = {"at": stamp, "kind": kind, "detail": detail[:500], "desk": os.path.basename(os.path.abspath(desk_root))}
    path = os.path.join(desk_root, "autonomy", ALERT_LOG)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True) + "\n")
    url = os.environ.get(WEBHOOK_ENV, "").strip()
    if not url:
        return False
    text = f"HyperGrok {kind.upper()} {stamp} [{record['desk']}]: {record['detail']}"
    body = json.dumps({"text": text, "content": text}).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "hypergrok-alerts/1"})
    try:
        with urllib.request.urlopen(request, timeout=10):
            return True
    except (urllib.error.URLError, OSError):
        return False


def write_metrics(desk_root: str, heartbeat: dict) -> str:
    path = os.path.join(desk_root, "autonomy", METRICS_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    status = heartbeat.get("status", "unknown")
    lines = [
        "# HELP hypergrok_up 1 when the engine wrote a heartbeat this tick",
        "# TYPE hypergrok_up gauge",
        "hypergrok_up 1",
        f'hypergrok_status{{status="{status}"}} 1',
        f"hypergrok_equity_usd {float(heartbeat.get('equity') or 0.0):.2f}",
        f"hypergrok_positions {int(heartbeat.get('positions') or 0)}",
        f"hypergrok_unprotected_positions {len(heartbeat.get('unprotected') or [])}",
        f"hypergrok_universe_size {int(heartbeat.get('universe') or 0)}",
        f"hypergrok_tick_sent {int(heartbeat.get('sent') or 0)}",
        f"hypergrok_tick_refused {int(heartbeat.get('refused') or 0)}",
        f"hypergrok_tick_gate_failed {int(heartbeat.get('gate_failed') or 0)}",
        f"hypergrok_halted {1 if status == 'halted' else 0}",
        f"hypergrok_heartbeat_unix {int(dt.datetime.now(dt.timezone.utc).timestamp())}",
    ]
    for name, info in (heartbeat.get("strategies") or {}).items():
        lines.append(f'hypergrok_strategy_slots{{strategy="{name}",status="{info.get("status")}"}} {int(info.get("slots") or 0)}')
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return path
