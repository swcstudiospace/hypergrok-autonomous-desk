#!/usr/bin/env python3
"""Measure execution from the desk's own records and recommend maker-first settings per market. Stdlib only.

  execution_stats.py --desk-root DIR [--json]

Reads every proposals/*.execution.json with maker-first `steps`, computes per market
the post count, full and partial maker fill rates, taker fallbacks, median time to
fill and the offset used, and writes autonomy/execution-stats.json with a bounded
recommendation the engine applies to the next entry ticket: an offset that moves
toward the mid when fills are scarce and away from it when they are plentiful, and
a wait that grows when fills arrive late. The rule is deliberately slow (one step
per run, clamped) so a handful of trades cannot swing it; it reads fees.json to
turn any maker rebate into a longer wait.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import policy_gate  # noqa: E402

TARGET_FILL_RATE = (0.45, 0.75)
OFFSET_STEP_BPS = 0.25
OFFSET_BOUNDS_BPS = (0.25, 4.0)
WAIT_STEP_S = 15
WAIT_BOUNDS_S = (15, 180)
MIN_SAMPLES = 5


def parse(stamp: str) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def collect(desk_root: str) -> dict[str, dict]:
    per: dict[str, dict] = {}
    for path in sorted(glob.glob(os.path.join(desk_root, "proposals", "*.execution.json"))):
        try:
            with open(path, encoding="utf-8") as handle:
                record = json.load(handle)
        except (OSError, json.JSONDecodeError):
            continue
        steps = record.get("steps") or []
        plan = record.get("execution_plan") or {}
        if not steps or plan.get("style") != "maker-first":
            continue
        coin = ((record.get("orders") or [{}])[0] or {}).get("coin") or "?"
        stat = per.setdefault(coin, {"posts": 0, "full_fills": 0, "partial_fills": 0, "fallbacks": 0, "rejected": 0, "skipped": 0, "fill_seconds": [], "offsets": [], "waits": []})
        names = [s.get("step") for s in steps]
        stat["posts"] += 1
        stat["offsets"].append(float(plan.get("maker_offset_bps") or 1.0))
        stat["waits"].append(int(plan.get("maker_wait_s") or 45))
        if "maker-rejected" in names:
            stat["rejected"] += 1
        wait = next((s for s in steps if s.get("step") == "maker-wait"), None)
        post = next((s for s in steps if s.get("step") == "maker-post"), None)
        state = (wait or {}).get("state") or {}
        if state.get("status") == "filled":
            stat["full_fills"] += 1
            a, b = parse((post or {}).get("at")), parse((wait or {}).get("at"))
            if a and b:
                stat["fill_seconds"].append((b - a).total_seconds())
        elif "protect-partial" in names:
            stat["partial_fills"] += 1
        if "taker-fallback" in names:
            stat["fallbacks"] += 1
        if "taker-skipped" in names:
            stat["skipped"] += 1
    return per


def recommend(stat: dict, maker_rebate: bool) -> dict | None:
    if stat["posts"] < MIN_SAMPLES:
        return None
    fill_rate = (stat["full_fills"] + 0.5 * stat["partial_fills"]) / stat["posts"]
    offset = statistics.median(stat["offsets"])
    wait = int(statistics.median(stat["waits"]))
    if fill_rate < TARGET_FILL_RATE[0]:
        offset -= OFFSET_STEP_BPS
    elif fill_rate > TARGET_FILL_RATE[1]:
        offset += OFFSET_STEP_BPS
    if stat["fill_seconds"] and statistics.median(stat["fill_seconds"]) > 0.7 * wait:
        wait += WAIT_STEP_S
    if maker_rebate:
        wait += WAIT_STEP_S
    offset = max(OFFSET_BOUNDS_BPS[0], min(OFFSET_BOUNDS_BPS[1], round(offset, 2)))
    wait = max(WAIT_BOUNDS_S[0], min(WAIT_BOUNDS_S[1], wait))
    return {"maker_offset_bps": offset, "maker_wait_s": wait, "observed_fill_rate": round(fill_rate, 3)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desk-root", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    fees_path = policy_gate.state_path(args.desk_root, "fees.json")
    fees = policy_gate.load_json(fees_path) if os.path.exists(fees_path) else {}
    maker_rebate = float((fees or {}).get("maker") or 0.0) < 0
    per = collect(args.desk_root)
    markets, recommended = {}, {}
    for coin, stat in sorted(per.items()):
        markets[coin] = {k: (round(statistics.median(v), 2) if k in ("fill_seconds", "offsets", "waits") and v else (None if k in ("fill_seconds", "offsets", "waits") else v)) for k, v in stat.items()}
        markets[coin]["fill_rate"] = round((stat["full_fills"] + 0.5 * stat["partial_fills"]) / stat["posts"], 3) if stat["posts"] else None
        rec = recommend(stat, maker_rebate)
        if rec:
            recommended[coin] = rec
    out = {"at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "fees": fees, "markets": markets, "recommended": recommended,
           "rule": {"target_fill_rate": TARGET_FILL_RATE, "offset_step_bps": OFFSET_STEP_BPS, "offset_bounds_bps": OFFSET_BOUNDS_BPS, "wait_step_s": WAIT_STEP_S, "wait_bounds_s": WAIT_BOUNDS_S, "min_samples": MIN_SAMPLES}}
    path = policy_gate.state_path(args.desk_root, "execution-stats.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(out, handle, indent=1, sort_keys=True)
    if args.json:
        print(json.dumps(out, indent=1, sort_keys=True))
    else:
        print(f"EXECUTION STATS | {out['at']} | {len(markets)} markets with maker-first records | fees {fees or 'unknown'}")
        for coin, m in markets.items():
            rec = recommended.get(coin)
            print(f"  {coin:<8} posts {m['posts']:>3}  fill {m['fill_rate']}  partial {m['partial_fills']}  fallback {m['fallbacks']}  skipped {m['skipped']}  median fill {m['fill_seconds']}s  offset {m['offsets']} bps"
                  + (f"  -> recommend offset {rec['maker_offset_bps']} bps, wait {rec['maker_wait_s']}s" if rec else "  (fewer than 5 samples; no change)"))
        print(f"written: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
