#!/usr/bin/env python3
"""The strategy gate: deterministic acceptance of a strategy before the engine may run it. Stdlib only.

  strategy_review.py --desk-root DIR --strategy NAME [--criteria template/strategy-criteria.json]
                     [--network mainnet] [--offline] [--json]

Backtests strategies/<NAME>/params.json on cached (or freshly fetched) hourly
history with the same code the engine runs, then applies the written criteria:
enough trades and days, profit factor, drawdown, fee load, out-of-sample sign,
and robustness under parameter perturbation. It writes strategies/<NAME>/review.json
signed with the desk's gate key over the exact RULES.md and params.json bytes.
A strategy with status paper or live and no eligible, fresh, matching review is
treated as draft by the engine. Agents may author strategies and run this; only
the user writes `status: live`.

Exit 0 eligible, 1 rejected, 2 input error.
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import policy_gate  # noqa: E402
from engine import backtest, data, strategies, universe  # noqa: E402
from engine.signals import DEFAULT_PARAMS  # noqa: E402

DEFAULT_CRITERIA = os.path.join(ROOT, "template", "strategy-criteria.json")
DEFAULT_LIMITS = {"max_risk_per_trade_pct": 0.5, "max_positions": 6, "max_notional_per_trade_usd": 5000, "max_leverage": 3, "max_slippage_bps": 10}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_history(desk_root: str, network: str, hours: int, top: int, offline: bool, interval: str = "1h", tag: str = "", floors: dict | None = None) -> tuple[dict, dict, dict, list[str]]:
    """Candles at `interval` covering `hours`, funding over the same span, szDecimals, and the coins that could not be read.

    `tag` names the offline funding cache. A coin the exchange would not serve is listed, not silently dropped: a
    review on a partial universe is not the review the criteria describe.
    """
    cache = data.CandleCache(os.path.join(desk_root, "data"), network, interval)
    now_ms = int(time.time() * 1000)
    bars, funding, sz, skipped = {}, {}, {}, []
    fname = f"{network}-funding{('-' + tag) if tag else ''}.json"
    if offline:
        for path in glob.glob(os.path.join(desk_root, "data", f"{network}-*-{interval}.json")):
            coin = os.path.basename(path)[len(network) + 1:-len(f"-{interval}.json")]
            bars[coin] = cache.load(coin)[:-1]
        fpath = os.path.join(desk_root, "data", fname)
        if os.path.exists(fpath):
            with open(fpath, encoding="utf-8") as handle:
                funding = json.load(handle)
        if top and len(bars) > top + 1:
            keep = sorted(bars, key=lambda c: -len(bars[c]))[: top + 1]
            bars = {c: bars[c] for c in keep if c in bars}
        return bars, funding, sz, skipped
    rows = data.meta_and_ctxs(network)
    sz = {r["coin"]: r["szDecimals"] for r in rows}
    coins = [r["coin"] for r in universe.rank_universe(rows, {"max_universe": top, **(floors or {})})]
    if "BTC" not in coins:
        coins.insert(0, "BTC")
    start = now_ms - hours * data.HOUR_MS
    for coin in coins:
        try:
            bars[coin] = cache.refresh(coin, hours, now_ms)[:-1]
            funding[coin] = data.funding_history(network, coin, start, now_ms)
        except data.DataError as exc:
            print(f"  {coin}: unavailable ({exc}); skipped", file=sys.stderr)
            skipped.append(coin)
    with open(os.path.join(desk_root, "data", fname), "w", encoding="utf-8") as handle:
        json.dump(funding, handle)
    return bars, funding, sz, skipped


def perturbations(params: dict, criteria: dict) -> list[tuple[str, dict]]:
    out = []
    pert = criteria.get("perturbations", {})
    for tilt in pert.get("weights_tilt", []):
        w = dict(params["weights"])
        biggest = max(w, key=w.get)
        others = [k for k in w if k != biggest]
        moved = w[biggest] * tilt
        w[biggest] -= moved
        for k in others:
            w[k] += moved / len(others) if others else 0.0
        total = sum(w.values()) or 1.0
        out.append((f"weights tilt {tilt:+}", {**params, "weights": {k: v / total for k, v in w.items()}}))
    for shift in pert.get("entry_threshold_shift", []):
        out.append((f"entry_threshold {shift:+}", {**params, "entry_threshold": max(0.1, float(params["entry_threshold"]) + shift)}))
    for scale in pert.get("stop_atr_scale", []):
        out.append((f"stop_atr x{scale}", {**params, "stop_atr_multiple": float(params["stop_atr_multiple"]) * scale}))
    return out


def evaluate(summary: dict, perturbed: list[dict], criteria: dict) -> tuple[list[dict], list[str]]:
    o, oos = summary["overall"], summary["out_of_sample"]
    checks = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    skipped = summary.get("skipped_coins") or []
    check("history-complete", not skipped, "every coin in the ranked universe was read" if not skipped else f"{len(skipped)} coins could not be read ({', '.join(skipped[:6])}{'...' if len(skipped) > 6 else ''}); a partial universe is not the review the criteria describe")
    check("trades", o["trades"] >= criteria["min_trades"], f"{o['trades']} trades vs min {criteria['min_trades']}")
    check("days", o["days"] >= criteria["min_days"], f"{o['days']} days vs min {criteria['min_days']}")
    pf = o["profit_factor"] if o["profit_factor"] is not None else 0.0
    check("profit-factor", pf >= criteria["min_profit_factor"], f"{pf} vs min {criteria['min_profit_factor']}")
    check("drawdown", o["max_drawdown_pct"] >= -criteria["max_drawdown_pct"], f"{o['max_drawdown_pct']}% vs max -{criteria['max_drawdown_pct']}%")
    fee_load = 100.0 * o["fees"] / criteria["initial_equity"]
    check("fee-load", fee_load <= criteria["max_fee_load_pct"], f"fees {fee_load:.2f}% of equity vs max {criteria['max_fee_load_pct']}%")
    check("out-of-sample", oos["total_return_pct"] > criteria["out_of_sample_min_return_pct"], f"OOS {oos['total_return_pct']:+.2f}% vs min {criteria['out_of_sample_min_return_pct']}%")
    recent = summary.get("recent")
    if recent and "recent_min_return_pct" in criteria:
        check("recent-window", recent["total_return_pct"] >= criteria["recent_min_return_pct"], f"last {criteria.get('recent_window_days', 30)}d {recent['total_return_pct']:+.2f}% vs floor {criteria['recent_min_return_pct']}%")
    for name in ("long_history", "wide_universe"):
        extra = summary.get(name)
        if extra and name in criteria:
            spec = criteria[name]
            label = name.replace("_", "-")
            if name == "wide_universe" and extra["coins"] <= extra.get("base_coins", 0):
                check(label, True, f"not wider than the base run: {extra['coins']} coins met the wide floors vs {extra['base_coins']} in the base universe; no separate evidence")
                continue
            check(label, extra["total_return_pct"] >= float(spec.get("min_return_pct", 0.0)) and extra["max_drawdown_pct"] >= -float(spec.get("max_drawdown_pct", 100.0)),
                  f"{extra['days']}d on {extra.get('coins', '?')} coins at {extra.get('bar_hours', 1)}h bars: return {extra['total_return_pct']:+.2f}% (min {spec.get('min_return_pct', 0.0)}%), "
                  f"maxDD {extra['max_drawdown_pct']:.2f}% (floor -{spec.get('max_drawdown_pct', 100.0)}%), {extra['trades']} trades")
    if perturbed:
        worst = min(p["total_return_pct"] for p in perturbed)
        positive = sum(1 for p in perturbed if p["total_return_pct"] > 0) / len(perturbed)
        check("robustness-worst", worst >= criteria["perturbation_max_loss_pct"], f"worst perturbation {worst:+.2f}% vs floor {criteria['perturbation_max_loss_pct']}%")
        check("robustness-fraction", positive >= criteria["perturbation_min_fraction_positive"], f"{positive:.0%} of perturbations positive vs min {criteria['perturbation_min_fraction_positive']:.0%}")
    return checks, [c["check"] for c in checks if not c["ok"]]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desk-root", required=True)
    parser.add_argument("--strategy", required=True)
    parser.add_argument("--criteria", default=DEFAULT_CRITERIA)
    parser.add_argument("--network", default="mainnet")
    parser.add_argument("--offline", action="store_true", help="use cached candles and funding only")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    folder = os.path.join(args.desk_root, "strategies", args.strategy)
    if not os.path.isfile(os.path.join(folder, "RULES.md")):
        print(f"strategy_review: {folder}/RULES.md not found", file=sys.stderr)
        return 2
    try:
        with open(args.criteria, encoding="utf-8") as handle:
            criteria = json.load(handle)
        params = dict(DEFAULT_PARAMS)
        params_path = os.path.join(folder, "params.json")
        if os.path.exists(params_path):
            with open(params_path, encoding="utf-8") as handle:
                params.update(json.load(handle))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"strategy_review: {exc}", file=sys.stderr)
        return 2
    limits = dict(DEFAULT_LIMITS)
    policy_path = os.path.join(args.desk_root, "autonomy.json")
    if os.path.exists(policy_path):
        try:
            with open(policy_path, encoding="utf-8") as handle:
                lim = json.load(handle).get("limits") or {}
            limits.update({k: lim[k] for k in DEFAULT_LIMITS if k in lim})
        except (OSError, json.JSONDecodeError):
            pass

    try:
        bars, funding, sz, skipped = load_history(args.desk_root, args.network, int(criteria["history_hours"]), int(criteria["universe_top"]), args.offline, "1h", "", criteria.get("universe_floors"))
    except data.DataError as exc:
        print(f"strategy_review: history unavailable: {exc}", file=sys.stderr)
        return 2
    if len(bars) < 3 or "BTC" not in bars:
        print("strategy_review: fewer than three coins with history, or no BTC", file=sys.stderr)
        return 2

    equity = float(criteria["initial_equity"])
    base = backtest.run_backtest(bars, funding, limits, params, equity, sz_decimals=sz)
    summary = backtest.summarise(base, recent_days=int(criteria.get("recent_window_days", 30)))
    perturbed = []
    for label, variant in perturbations(params, criteria):
        res = backtest.summarise(backtest.run_backtest(bars, funding, limits, variant, equity, sz_decimals=sz))["overall"]
        perturbed.append({"label": label, "total_return_pct": res["total_return_pct"], "max_drawdown_pct": res["max_drawdown_pct"], "trades": res["trades"]})
    if criteria.get("long_history"):
        spec = criteria["long_history"]
        try:
            lbars, lfund, lsz, lskip = load_history(args.desk_root, args.network, int(spec["bars"]) * int(spec["bar_hours"]), int(criteria["universe_top"]), args.offline, f"{int(spec['bar_hours'])}h", "long", criteria.get("universe_floors"))
            skipped += [c for c in lskip if c not in skipped]
            if len(lbars) >= 3 and "BTC" in lbars:
                lres = backtest.run_backtest(lbars, lfund, limits, {**params, "bar_hours": int(spec["bar_hours"])}, equity, sz_decimals=lsz or sz)
                lsum = backtest.summarise(lres)["overall"]
                summary["long_history"] = {**lsum, "coins": len(lbars), "bar_hours": int(spec["bar_hours"])}
            else:
                summary["long_history"] = None
        except data.DataError as exc:
            print(f"  long history unavailable: {exc}", file=sys.stderr)
            summary["long_history"] = None
    if criteria.get("wide_universe"):
        spec = criteria["wide_universe"]
        try:
            floors = {k: float(spec[k]) for k in ("min_day_volume_usd", "min_open_interest_usd") if k in spec}
            wbars, wfund, wsz, wskip = load_history(args.desk_root, args.network, int(criteria["history_hours"]), int(spec["top"]), args.offline, "1h", "", floors)
            skipped += [c for c in wskip if c not in skipped]
            if len(wbars) >= 3 and "BTC" in wbars:
                wres = backtest.run_backtest(wbars, wfund, limits, params, equity, sz_decimals=wsz or sz)
                summary["wide_universe"] = {**backtest.summarise(wres)["overall"], "coins": len(wbars), "base_coins": len(bars), "bar_hours": 1}
            else:
                summary["wide_universe"] = None
        except data.DataError as exc:
            print(f"  wide universe unavailable: {exc}", file=sys.stderr)
            summary["wide_universe"] = None
    summary["skipped_coins"] = skipped
    checks, failed = evaluate(summary, perturbed, criteria)
    verdict = "eligible" if not failed else "rejected"
    reviewed_at = now_iso()
    files_sha = strategies.files_digest(folder)
    key = policy_gate.gate_key(args.desk_root)
    review = {
        "strategy": args.strategy, "verdict": verdict, "reviewed_at": reviewed_at, "files_sha256": files_sha,
        "network": args.network, "coins": sorted(bars), "bars": max(len(b) for b in bars.values()), "limits": limits,
        "params": params, "criteria": criteria, "summary": summary, "perturbations": perturbed, "checks": checks, "failed": failed,
        "curve": base["curve"][::24],
        "token": strategies.review_token(key, files_sha, verdict, reviewed_at),
        "note": "eligible means the rule set met the written criteria on this history; it is not a forecast and does not set status",
    }
    with open(os.path.join(folder, "review.json"), "w", encoding="utf-8") as handle:
        json.dump(review, handle, indent=1, sort_keys=True)
    if args.json:
        print(json.dumps({k: v for k, v in review.items() if k not in ("token",)}, indent=1))
    else:
        print(f"STRATEGY REVIEW | {args.strategy} | {verdict.upper()} | {reviewed_at} | {len(bars)} coins, {review['bars']} bars")
        print(backtest.render(summary))
        for p in perturbed:
            print(f"  perturbation {p['label']:<24} return {p['total_return_pct']:+7.2f}%  maxDD {p['max_drawdown_pct']:6.2f}%  trades {p['trades']}")
        for c in checks:
            print(f"  [{'ok' if c['ok'] else 'FAIL'}] {c['check']}: {c['detail']}")
        print(f"review written: {os.path.join(folder, 'review.json')}")
        if verdict == "eligible":
            print("next: the strategy may be set to status: paper (testnet); only the user sets status: live")
    return 0 if verdict == "eligible" else 1


if __name__ == "__main__":
    sys.exit(main())
