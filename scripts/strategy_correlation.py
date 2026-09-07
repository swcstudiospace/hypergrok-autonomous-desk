#!/usr/bin/env python3
"""Daily-return correlation between reviewed strategies, from their saved reviews. Stdlib only.

  strategy_correlation.py --desk-root DIR [--json]

For every strategies/<name>/review.json that carries a backtest curve, computes the
calendar-day log returns and the pairwise correlation, and prints the matrix with the
combined equal-weight curve's return and drawdown against each strategy alone. A pair
above 0.7 is one bet wearing two names; a pair near zero is the diversification the
share budget is for. This report reads only; it changes no share and no status.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from engine import backtest  # noqa: E402


def load_curves(desk_root: str) -> dict[str, dict]:
    out = {}
    root = os.path.join(desk_root, "strategies")
    if not os.path.isdir(root):
        return out
    for name in sorted(os.listdir(root)):
        path = os.path.join(root, name, "review.json")
        if not os.path.exists(path):
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                review = json.load(handle)
        except (OSError, json.JSONDecodeError):
            continue
        curve = review.get("curve")
        if curve:
            out[name] = {"curve": [tuple(c) for c in curve], "summary": review.get("summary", {}).get("overall", {})}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desk-root", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    curves = load_curves(args.desk_root)
    if len(curves) < 2:
        print("strategy_correlation: fewer than two reviews carry a curve; run strategy_review.py on at least two strategies", file=sys.stderr)
        return 2
    returns = {name: backtest.daily_returns({"curve": info["curve"]}) for name, info in curves.items()}
    names = sorted(returns)
    matrix = {a: {b: backtest.correlation(returns[a], returns[b]) for b in names} for a in names}
    days = sorted(set.intersection(*(set(r) for r in returns.values())))
    combined = {d: sum(returns[n][d] for n in names) / len(names) for d in days}
    equity, peak, max_dd = 1.0, 1.0, 0.0
    for d in days:
        equity *= 2.718281828459045 ** combined[d]
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1)
    out = {"strategies": names, "correlation": matrix, "combined_equal_weight": {"days": len(days), "total_return_pct": round(100 * (equity - 1), 2), "max_drawdown_pct": round(100 * max_dd, 2)},
           "alone": {n: {"total_return_pct": curves[n]["summary"].get("total_return_pct"), "max_drawdown_pct": curves[n]["summary"].get("max_drawdown_pct")} for n in names}}
    if args.json:
        print(json.dumps(out, indent=1))
        return 0
    print("STRATEGY CORRELATION (daily log returns of the reviewed backtests)")
    print("".ljust(16) + "".join(n[:12].rjust(13) for n in names))
    for a in names:
        print(a[:14].ljust(16) + "".join(("%.2f" % matrix[a][b] if matrix[a][b] is not None else "n/a").rjust(13) for b in names))
    print(f"combined equal-weight over {len(days)} common days: return {out['combined_equal_weight']['total_return_pct']:+.2f}%  maxDD {out['combined_equal_weight']['max_drawdown_pct']:.2f}%")
    for n in names:
        print(f"  {n:<20} alone: return {out['alone'][n]['total_return_pct']}%  maxDD {out['alone'][n]['max_drawdown_pct']}%")
    print("a pair above 0.7 is one bet with two names; the share budget rewards pairs near zero")
    return 0


if __name__ == "__main__":
    sys.exit(main())
