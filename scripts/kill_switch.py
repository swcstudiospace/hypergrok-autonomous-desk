#!/usr/bin/env python3
"""Halt or resume autonomous sending. Stdlib Python only; touches no key.

  kill_switch.py halt   --desk-root DIR --reason "text"
  kill_switch.py resume --desk-root DIR --by "user"
  kill_switch.py status --desk-root DIR

A halt file blocks every send that can open or increase exposure. Reduce-only
tickets (closes, protective stops) still pass the policy gate while halted, so
the desk can always get flat. Only the user resumes.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import alerts  # noqa: E402

STATE_DIR = "autonomy"
HALT_FILE = "HALT"
EVENTS_LOG = "events.jsonl"


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def halt_path(desk_root: str) -> str:
    return os.path.join(desk_root, STATE_DIR, HALT_FILE)


def log_event(desk_root: str, row: dict) -> None:
    path = os.path.join(desk_root, STATE_DIR, EVENTS_LOG)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def halt(desk_root: str, reason: str, by: str) -> int:
    path = halt_path(desk_root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    record = {"halted_at": now_iso(), "reason": reason, "by": by}
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
    log_event(desk_root, {"type": "halt", "at": record["halted_at"], "reason": reason, "by": by})
    alerts.send(desk_root, "halt", f"by {by}: {reason}")
    print(f"HALTED {record['halted_at']} by {by}: {reason}")
    print("new risk is blocked; reduce-only tickets still pass the policy gate")
    return 0


def resume(desk_root: str, by: str) -> int:
    path = halt_path(desk_root)
    if not os.path.exists(path):
        print("not halted")
        return 0
    with open(path, encoding="utf-8") as handle:
        record = json.load(handle)
    os.remove(path)
    stamp = now_iso()
    log_event(desk_root, {"type": "resume", "at": stamp, "by": by, "previous": record})
    print(f"RESUMED {stamp} by {by} (was halted {record.get('halted_at')}: {record.get('reason')})")
    return 0


def status(desk_root: str) -> int:
    path = halt_path(desk_root)
    if not os.path.exists(path):
        print("status: running (no halt file)")
        return 0
    with open(path, encoding="utf-8") as handle:
        record = json.load(handle)
    print(f"status: HALTED since {record.get('halted_at')} by {record.get('by')}: {record.get('reason')}")
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("halt")
    p.add_argument("--desk-root", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--by", default="desk")
    p = sub.add_parser("resume")
    p.add_argument("--desk-root", required=True)
    p.add_argument("--by", required=True, help="who resumed; the desk itself never does")
    p = sub.add_parser("status")
    p.add_argument("--desk-root", required=True)
    args = parser.parse_args(argv)
    if args.command == "halt":
        return halt(args.desk_root, args.reason, args.by)
    if args.command == "resume":
        if args.by.strip().lower() in ("desk", "bot", "agent", "claude", "grok"):
            print("resume needs a human --by value; the desk does not resume itself", file=sys.stderr)
            return 2
        return resume(args.desk_root, args.by)
    return status(args.desk_root)


if __name__ == "__main__":
    sys.exit(main())
