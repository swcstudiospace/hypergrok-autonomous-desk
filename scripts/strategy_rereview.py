#!/usr/bin/env python3
"""Walk-forward re-review of every paper or live strategy, with automatic demotion. Stdlib only.

  strategy_rereview.py --desk-root DIR [--criteria ...] [--network mainnet] [--dry-run] [--json]

Meant for a schedule the user owns (weekly cron; deploy/supervisor-cron.example).
For each strategies/<name>/ with status paper or live it reruns strategy_review.py
on fresh history, which now includes the recent-window criterion. A rejected
review demotes the strategy one rung: live becomes paper, paper becomes draft.
The demotion is written into RULES.md by this script, which is the only path
that ever moves a status downward on its own; nothing here ever moves one up.
Every demotion is logged to autonomy/events.jsonl and sent to the alert webhook.

Exit 0 when nothing was demoted, 1 when something was, 2 on an input error.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import policy_gate  # noqa: E402
from engine import alerts, strategies  # noqa: E402

STATUS_RE = re.compile(r"^(status:\s*)(draft|paper|live)(\s*)$", re.MULTILINE)
DEMOTE = {"live": "paper", "paper": "draft"}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def demote(folder: str, current: str) -> str:
    rules = os.path.join(folder, "RULES.md")
    with open(rules, encoding="utf-8") as handle:
        text = handle.read()
    target = DEMOTE[current]
    new_text, count = STATUS_RE.subn(lambda m: f"{m.group(1)}{target}{m.group(3)}", text, count=1)
    if count != 1:
        raise RuntimeError(f"{rules}: could not find a single status line to demote")
    with open(rules, "w", encoding="utf-8") as handle:
        handle.write(new_text)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desk-root", required=True)
    parser.add_argument("--criteria", default=os.path.join(ROOT, "template", "strategy-criteria.json"))
    parser.add_argument("--network", default="mainnet")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="review and report; do not demote")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    root = os.path.join(args.desk_root, "strategies")
    if not os.path.isdir(root):
        print("strategy_rereview: no strategies folder", file=sys.stderr)
        return 2
    results = []
    demoted = 0
    for name in sorted(os.listdir(root)):
        folder = os.path.join(root, name)
        rules = os.path.join(folder, "RULES.md")
        if not os.path.isfile(rules):
            continue
        with open(rules, encoding="utf-8") as handle:
            status = strategies.parse_frontmatter(handle.read(6000)).get("status", "draft")
        if status not in DEMOTE:
            results.append({"strategy": name, "status": status, "action": "skipped (draft)"})
            continue
        argv_review = [sys.executable, os.path.join(ROOT, "scripts", "strategy_review.py"), "--desk-root", args.desk_root, "--strategy", name, "--criteria", args.criteria, "--network", args.network, "--json"]
        if args.offline:
            argv_review.append("--offline")
        proc = subprocess.run(argv_review, capture_output=True, text=True, check=False)
        if proc.returncode == 2:
            results.append({"strategy": name, "status": status, "action": "review unavailable; status unchanged", "detail": proc.stderr.strip()[-300:]})
            continue
        try:
            review = json.loads(proc.stdout)
            verdict, failed = review.get("verdict"), review.get("failed", [])
        except json.JSONDecodeError:
            verdict, failed = ("eligible" if proc.returncode == 0 else "rejected"), []
        entry = {"strategy": name, "status": status, "verdict": verdict, "failed": failed}
        if verdict == "eligible":
            entry["action"] = "kept"
        elif args.dry_run:
            entry["action"] = f"would demote {status} -> {DEMOTE[status]}"
        else:
            new_status = demote(folder, status)
            demoted += 1
            entry["action"] = f"demoted {status} -> {new_status}"
            stamp = now_iso()
            policy_gate.append_jsonl(policy_gate.state_path(args.desk_root, policy_gate.EVENTS_LOG),
                                     {"type": "strategy_demoted", "at": stamp, "strategy": name, "from": status, "to": new_status, "failed": failed, "by": "strategy_rereview"})
            alerts.send(args.desk_root, "strategy-demoted", f"{name}: {status} -> {new_status}; failed {', '.join(failed) or 'review'}")
        results.append(entry)
    if args.json:
        print(json.dumps({"at": now_iso(), "results": results}, indent=1))
    else:
        print(f"STRATEGY RE-REVIEW | {now_iso()} | {len(results)} strategies | {demoted} demoted")
        for r in results:
            print(f"  {r['strategy']:<24} {r['status']:<6} {r.get('verdict', '-'):<9} {r['action']}" + (f" ({', '.join(r['failed'])})" if r.get("failed") else ""))
    return 1 if demoted else 0


if __name__ == "__main__":
    sys.exit(main())
