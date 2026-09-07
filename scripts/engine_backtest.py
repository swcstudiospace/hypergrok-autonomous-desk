#!/usr/bin/env python3
"""Backtest the systematic engine on real Hyperliquid history. Stdlib only; public reads only.

  engine_backtest.py --desk-root DIR [--network mainnet] [--hours 5000] [--top 20] [--params strategies/hg-systematic/params.json]
                     [--equity 10000] [--ablate] [--out data/backtest-<UTC>.json]

Reads the current liquid universe, downloads hourly candles and funding for each
coin into <desk-root>/data, runs the same signal and sizing code the live engine
uses, and prints a distribution with an in-sample / out-of-sample split.
`--ablate` reruns with each factor weight zeroed so the reader can see what each
one contributes. No number here is a forecast.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import backtest, data, universe  # noqa: E402
from engine.signals import DEFAULT_PARAMS  # noqa: E402

DEFAULT_LIMITS = {"max_risk_per_trade_pct": 0.5, "max_positions": 6, "max_notional_per_trade_usd": 5000, "max_leverage": 3, "max_slippage_bps": 10}


def load_params(path: str | None) -> dict:
    if not path:
        return dict(DEFAULT_PARAMS)
    with open(path, encoding="utf-8") as handle:
        return {**DEFAULT_PARAMS, **json.load(handle)}


def load_limits(desk_root: str) -> dict:
    path = os.path.join(desk_root, "autonomy.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            limits = json.load(handle).get("limits") or {}
        return {**DEFAULT_LIMITS, **{k: limits[k] for k in list(DEFAULT_LIMITS) + ["risk_ladder"] if k in limits}}
    return dict(DEFAULT_LIMITS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desk-root", required=True)
    parser.add_argument("--network", default="mainnet")
    parser.add_argument("--hours", type=int, default=5000, help="history length in bars (each bar is --bar-hours long)")
    parser.add_argument("--bar-hours", type=int, default=1, choices=(1, 4, 24), help="candle size; 4h reaches back to 2024, 1d to 2020")
    parser.add_argument("--top", type=int, default=20)
    parser.add_argument("--params")
    parser.add_argument("--equity", type=float, default=10_000.0)
    parser.add_argument("--ablate", action="store_true")
    parser.add_argument("--out")
    args = parser.parse_args(argv)

    params = load_params(args.params)
    limits = load_limits(args.desk_root)
    now_ms = int(time.time() * 1000)
    try:
        rows = data.meta_and_ctxs(args.network)
    except data.DataError as exc:
        print(f"backtest: {exc}", file=sys.stderr)
        return 2
    ranked = universe.rank_universe(rows, {"max_universe": args.top})
    coins = [r["coin"] for r in ranked]
    if "BTC" not in coins:
        coins.insert(0, "BTC")
    sz_decimals = {r["coin"]: r["szDecimals"] for r in rows}
    print(f"universe ({len(coins)}): {', '.join(coins)}")

    interval = {1: "1h", 4: "4h", 24: "1d"}[args.bar_hours]
    params = {**params, "bar_hours": args.bar_hours}
    cache = data.CandleCache(os.path.join(args.desk_root, "data"), args.network, interval)
    bars_by_coin, funding_by_coin = {}, {}
    start_ms = now_ms - args.hours * args.bar_hours * data.HOUR_MS
    for coin in coins:
        try:
            bars = cache.refresh(coin, args.hours * args.bar_hours, now_ms)
            bars = bars[:-1]
            funding = data.funding_history(args.network, coin, start_ms, now_ms)
        except data.DataError as exc:
            print(f"  {coin}: unavailable ({exc}); skipped")
            continue
        bars_by_coin[coin] = bars
        funding_by_coin[coin] = funding
        print(f"  {coin}: {len(bars)} bars from {dt.datetime.fromtimestamp(bars[0]['t'] / 1000, dt.timezone.utc):%Y-%m-%d} , {len(funding)} funding rows")
    if len(bars_by_coin) < 3 or "BTC" not in bars_by_coin:
        print("backtest: fewer than three coins with data, or no BTC for the regime filter", file=sys.stderr)
        return 2

    result = backtest.run_backtest(bars_by_coin, funding_by_coin, limits, params, args.equity, sz_decimals=sz_decimals)
    summary = backtest.summarise(result)
    print(f"\nlimits {json.dumps(limits)}\nparams {json.dumps({k: v for k, v in params.items() if k != 'weights'})} weights {params['weights']}\n")
    print(backtest.render(summary))
    out = args.out or os.path.join(args.desk_root, "data", f"backtest-{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}.json")
    backtest.save(result, summary, out)
    print(f"\nsaved {out}")

    if args.ablate:
        print("\nablation (each factor weight set to zero, others renormalised):")
        active = [k for k, v in params["weights"].items() if v]
        for name in active:
            weights = {k: (0.0 if k == name else v) for k, v in params["weights"].items()}
            total = sum(weights.values()) or 1.0
            variant = {**params, "weights": {k: v / total for k, v in weights.items()}}
            res = backtest.run_backtest(bars_by_coin, funding_by_coin, limits, variant, args.equity, sz_decimals=sz_decimals)
            s = backtest.summarise(res)["overall"]
            print(f"  without {name:<9}: return {s['total_return_pct']:+.2f}%  sharpe {s['sharpe']}  maxDD {s['max_drawdown_pct']:.2f}%  trades {s['trades']}")
        for name in active:
            variant = {**params, "weights": {k: (1.0 if k == name else 0.0) for k in params["weights"]}}
            res = backtest.run_backtest(bars_by_coin, funding_by_coin, limits, variant, args.equity, sz_decimals=sz_decimals)
            s = backtest.summarise(res)["overall"]
            print(f"  only    {name:<9}: return {s['total_return_pct']:+.2f}%  sharpe {s['sharpe']}  maxDD {s['max_drawdown_pct']:.2f}%  trades {s['trades']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
