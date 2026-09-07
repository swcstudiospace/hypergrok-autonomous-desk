"""Drawdown-aware risk ladder, shared by the backtester, the engine's sizing and the policy gate. Stdlib only.

`limits.risk_ladder` in autonomy.json is a list of rungs, each {"drawdown_pct": x, "scale": s},
ascending in drawdown. When equity sits x% or more below its peak, the risk budget per
trade is multiplied by the scale of the deepest rung reached. Recovery is implicit:
as equity climbs back within the first rung the scale returns to 1. The peak is the
highest equity the desk has recorded on that network, kept in autonomy/equity-peak-<network>.json
by the gate; the backtester tracks it in memory. A ladder can only reduce risk, so it
sits inside the ceilings rather than beside them.
"""

from __future__ import annotations

import json
import os

DEFAULT_LADDER = [{"drawdown_pct": 3.0, "scale": 0.5}, {"drawdown_pct": 6.0, "scale": 0.25}]


def validate_ladder(ladder) -> list[str]:
    problems = []
    if ladder is None:
        return problems
    if not isinstance(ladder, list):
        return ["limits.risk_ladder must be a list of {drawdown_pct, scale}"]
    last = 0.0
    for i, rung in enumerate(ladder):
        if not isinstance(rung, dict):
            problems.append(f"limits.risk_ladder[{i}] must be an object")
            continue
        dd, scale = rung.get("drawdown_pct"), rung.get("scale")
        if not isinstance(dd, (int, float)) or dd <= last:
            problems.append(f"limits.risk_ladder[{i}].drawdown_pct must be a number greater than the previous rung")
        else:
            last = float(dd)
        if not isinstance(scale, (int, float)) or not 0 < scale <= 1:
            problems.append(f"limits.risk_ladder[{i}].scale must be in (0, 1]")
    return problems


def ladder_scale(peak: float, equity: float, ladder: list[dict] | None) -> tuple[float, float]:
    """(scale, drawdown_pct) for the current equity against its peak."""
    if not ladder or peak <= 0:
        return 1.0, 0.0
    drawdown = max(0.0, 100.0 * (peak - equity) / peak)
    scale = 1.0
    for rung in ladder:
        if drawdown >= float(rung["drawdown_pct"]):
            scale = min(scale, float(rung["scale"]))
    return scale, drawdown


def peak_path(desk_root: str, network: str) -> str:
    return os.path.join(desk_root, "autonomy", f"equity-peak-{network}.json")


def update_peak(desk_root: str, network: str, equity: float, stamp: str) -> float:
    """Raise the stored peak if equity exceeds it; return the peak in force."""
    path = peak_path(desk_root, network)
    peak = 0.0
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as handle:
                peak = float(json.load(handle).get("peak_equity_usd") or 0.0)
        except (OSError, ValueError, json.JSONDecodeError):
            peak = 0.0
    if equity > peak:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"network": network, "peak_equity_usd": equity, "recorded_at": stamp}, handle)
        peak = equity
    return peak
