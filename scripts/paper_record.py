#!/usr/bin/env python3
"""The paper-record gate: a strategy may be offered `live` only after its paper trades resemble its backtest. Stdlib only.

  paper_record.py --desk-root DIR --strategy NAME [--criteria template/strategy-criteria.json] [--json]

Reads the engine's realised_gain / realised_loss events for the strategy on testnet,
compares the paper record with the distribution in the strategy's signed review
(win rate, average hold, stop rate, drawdown), applies the `paper` block of the
criteria, and writes strategies/<NAME>/paper-record.json signed with the gate key
over the review's file digest. The engine refuses `status: live` without a
`ready` paper record that matches the current review. Nobody hand-writes it.

Exit 0 ready, 1 not yet, 2 input error.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import policy_gate  # noqa: E402
from engine import strategies  # noqa: E402

DEFAULT_CRITERIA = os.path.join(ROOT, "template", "strategy-criteria.json")


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def paper_trades(desk_root: str, strategy: str, since: str | None) -> list[dict]:
    rows = policy_gate.read_jsonl(policy_gate.state_path(desk_root, policy_gate.EVENTS_LOG))
    out = []
    for row in rows:
        if row.get("type") not in ("realised_gain", "realised_loss"):
            continue
        if row.get("strategy") != strategy or row.get("network") != "testnet" or row.get("adopted"):
            continue
        if since and str(row.get("at", "")) < since:
            continue
        out.append(row)
    return out


def record_stats(trades: list[dict]) -> dict:
    if not trades:
        return {"trades": 0}
    pnls = [float(t.get("pnl_usd") or 0.0) for t in trades]
    wins = [p for p in pnls if p > 0]
    equity, peak, max_dd = 0.0, 0.0, 0.0
    for p in pnls:
        equity += p
        peak = max(peak, equity)
        max_dd = min(max_dd, equity - peak)
    holds = [float(t.get("hold_hours") or 0.0) for t in trades]
    stops = sum(1 for t in trades if str(t.get("exit", "")).startswith("stop"))
    first, last = min(t["at"] for t in trades), max(t["at"] for t in trades)
    days = (dt.datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ") - dt.datetime.strptime(first, "%Y-%m-%dT%H:%M:%SZ")).total_seconds() / 86400
    return {"trades": len(trades), "days": round(days, 1), "net_pnl_usd": round(sum(pnls), 2), "win_rate_pct": round(100 * len(wins) / len(trades), 1),
            "avg_hold_hours": round(sum(holds) / len(holds), 1), "stop_rate_pct": round(100 * stops / len(trades), 1), "max_drawdown_usd": round(max_dd, 2),
            "first": first, "last": last}


def evaluate(paper: dict, review: dict, criteria: dict, equity_usd: float) -> tuple[list[dict], list[str]]:
    c = criteria["paper"]
    bt = review["summary"]["overall"]
    checks = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    check("trades", paper.get("trades", 0) >= c["min_trades"], f"{paper.get('trades', 0)} paper trades vs min {c['min_trades']}")
    check("days", paper.get("days", 0) >= c["min_days"], f"{paper.get('days', 0)} days vs min {c['min_days']}")
    if paper.get("trades", 0):
        check("win-rate", abs(paper["win_rate_pct"] - bt["win_rate_pct"]) <= c["win_rate_tolerance_pct"], f"paper {paper['win_rate_pct']}% vs backtest {bt['win_rate_pct']}% (tolerance {c['win_rate_tolerance_pct']} points)")
        ref_hold = max(bt["avg_hold_hours"], 1.0)
        check("hold", abs(paper["avg_hold_hours"] - ref_hold) / ref_hold * 100 <= c["hold_hours_tolerance_pct"], f"paper {paper['avg_hold_hours']}h vs backtest {bt['avg_hold_hours']}h (tolerance {c['hold_hours_tolerance_pct']}%)")
        exits = bt.get("exits", {})
        bt_stop_rate = 100 * exits.get("stop", 0) / max(bt["trades"], 1)
        check("stop-rate", abs(paper["stop_rate_pct"] - bt_stop_rate) <= c["stop_rate_tolerance_pct"], f"paper {paper['stop_rate_pct']}% vs backtest {bt_stop_rate:.1f}% (tolerance {c['stop_rate_tolerance_pct']} points)")
        dd_pct = 100 * paper["max_drawdown_usd"] / equity_usd if equity_usd > 0 else 0.0
        floor = bt["max_drawdown_pct"] * c["max_drawdown_multiple_of_backtest"]
        check("drawdown", dd_pct >= floor, f"paper {dd_pct:.2f}% of equity vs floor {floor:.2f}% ({c['max_drawdown_multiple_of_backtest']}x backtest)")
    return checks, [x["check"] for x in checks if not x["ok"]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desk-root", required=True)
    parser.add_argument("--strategy", required=True)
    parser.add_argument("--criteria", default=DEFAULT_CRITERIA)
    parser.add_argument("--equity", type=float, default=None, help="testnet equity to express drawdown against (default: the policy's start-of-day file or 10000)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    folder = os.path.join(args.desk_root, "strategies", args.strategy)
    try:
        with open(args.criteria, encoding="utf-8") as handle:
            criteria = json.load(handle)
        key = policy_gate.gate_key(args.desk_root)
    except (OSError, json.JSONDecodeError, policy_gate.GateError) as exc:
        print(f"paper_record: {exc}", file=sys.stderr)
        return 2
    now = dt.datetime.now(dt.timezone.utc)
    review, reason = strategies.load_review(folder, key, now)
    if review is None or review.get("verdict") != "eligible":
        print(f"paper_record: no eligible review to compare against ({reason})", file=sys.stderr)
        return 2
    trades = paper_trades(args.desk_root, args.strategy, review.get("reviewed_at"))
    paper = record_stats(trades)
    equity = args.equity
    if equity is None:
        equity = 10_000.0
        for name in sorted(os.listdir(policy_gate.state_path(args.desk_root))) if os.path.isdir(policy_gate.state_path(args.desk_root)) else []:
            if name.startswith("day-testnet-"):
                try:
                    equity = float(policy_gate.load_json(policy_gate.state_path(args.desk_root, name))["start_equity_usd"]) or equity
                except (policy_gate.GateError, KeyError, ValueError):
                    pass
    checks, failed = evaluate(paper, review, criteria, equity)
    verdict = "ready" if not failed else "not-yet"
    recorded_at = now_iso()
    record = {"strategy": args.strategy, "verdict": verdict, "recorded_at": recorded_at, "review_files_sha256": review["files_sha256"],
              "reviewed_at": review["reviewed_at"], "paper": paper, "checks": checks, "failed": failed, "equity_usd": equity,
              "token": strategies.review_token(key, review["files_sha256"], f"paper:{verdict}", recorded_at),
              "note": "ready means the paper trades since the review resemble the backtest; it is the last gate before the user may write status: live"}
    with open(os.path.join(folder, "paper-record.json"), "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=1, sort_keys=True)
    if args.json:
        print(json.dumps({k: v for k, v in record.items() if k != "token"}, indent=1))
    else:
        print(f"PAPER RECORD | {args.strategy} | {verdict.upper()} | {recorded_at} | {paper.get('trades', 0)} paper trades since review {review['reviewed_at']}")
        for c in checks:
            print(f"  [{'ok' if c['ok'] else 'FAIL'}] {c['check']}: {c['detail']}")
        print("next: the user may write status: live" if verdict == "ready" else "next: keep paper trading; rerun after more closed trades")
    return 0 if verdict == "ready" else 1


if __name__ == "__main__":
    sys.exit(main())
