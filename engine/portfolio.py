"""From scores to a target book and to the tickets the gate reads. Stdlib only."""

from __future__ import annotations

import datetime as dt
import math
from decimal import ROUND_DOWN, Decimal

from engine.signals import DEFAULT_PARAMS

TAKER_FEE_DEFAULT = 0.00045
MARGIN_USE_CAP = 0.5
STRATEGY_NAME = "hg-systematic"


def round_down(value: float, decimals: int) -> float:
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_DOWN))


def select_targets(scored: dict[str, dict], regime: dict, held: dict[str, dict], params: dict | None, max_positions: int) -> dict:
    """Decide which coins to hold long, short, and which held positions to exit.

    `held` maps coin -> {"side": "long"|"short", "opened_at_ms": int, "score_at_entry": float}.
    Returns {"enter": {coin: "long"|"short"}, "exit": {coin: reason}, "keep": {coin: side}}.
    """
    p = {**DEFAULT_PARAMS, **(params or {})}
    enter_th, exit_th = float(p["entry_threshold"]), float(p["exit_threshold"])
    max_hold_ms = int(p["max_hold_hours"]) * 3_600_000
    min_hold_ms = int(p["min_hold_hours"]) * 3_600_000
    now_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    exits, keep = {}, {}
    for coin, pos in held.items():
        info = scored.get(coin)
        if info is None:
            exits[coin] = "coin left the universe or has no fresh signal"
            continue
        score = info["score"]
        sign = 1.0 if pos["side"] == "long" else -1.0
        opened = pos.get("opened_at_ms")
        age_ms = now_ms - int(opened if opened is not None else now_ms)
        if age_ms < min_hold_ms:
            keep[coin] = pos["side"]
        elif score * sign < exit_th:
            exits[coin] = f"score {score:+.2f} crossed the exit threshold for a {pos['side']}"
        elif age_ms > max_hold_ms:
            exits[coin] = f"held longer than {p['max_hold_hours']}h"
        else:
            keep[coin] = pos["side"]
    slots = max(0, int(max_positions) - len(keep))
    long_cap = slots if regime.get("long_bias", 0) >= 0 else slots // 2
    short_cap = slots if regime.get("long_bias", 0) <= 0 else slots // 2
    ranked = sorted(scored.items(), key=lambda kv: -abs(kv[1]["score"]))
    enter = {}
    for coin, info in ranked:
        if len(enter) >= slots:
            break
        if coin in keep or coin in exits:
            continue
        score = info["score"]
        if score >= enter_th and sum(1 for s in enter.values() if s == "long") < long_cap:
            enter[coin] = "long"
        elif score <= -enter_th and sum(1 for s in enter.values() if s == "short") < short_cap:
            enter[coin] = "short"
    return {"enter": enter, "exit": exits, "keep": keep}


def size_position(equity: float, risk_pct: float, entry: float, stop_distance: float, vol_annual: float, params: dict,
                  limits: dict, sz_decimals: int, taker_fee: float = TAKER_FEE_DEFAULT, gross_scale: float = 1.0) -> dict:
    """Risk-budget size on a stressed stop, then capped by vol target, notional cap and margin."""
    p = {**DEFAULT_PARAMS, **(params or {})}
    slippage_bps = float(limits["max_slippage_bps"])
    slip = entry * slippage_bps / 10_000
    fees_per_unit = (entry + (entry - stop_distance)) * taker_fee
    stressed = stop_distance + slip + fees_per_unit
    risk_usd = equity * (risk_pct / 100.0) * gross_scale
    raw_size = risk_usd / stressed if stressed > 0 else 0.0
    daily_vol = vol_annual / math.sqrt(365) if vol_annual > 0 else 0.0
    vol_cap_notional = equity * (float(p["target_daily_vol_pct"]) / 100.0) / daily_vol if daily_vol > 0 else float("inf")
    caps = [vol_cap_notional, float(limits["max_notional_per_trade_usd"]), equity * float(limits["max_leverage"]) * MARGIN_USE_CAP]
    notional_cap = min(caps)
    size = min(raw_size, notional_cap / entry if entry > 0 else 0.0)
    size = round_down(size, sz_decimals)
    notional = size * entry
    return {
        "size": size, "notional_usd": round(notional, 2), "risk_usd": round(size * stressed, 2), "stressed_distance": round(stressed, 6),
        "slippage_bps": slippage_bps, "binding_cap": ["vol", "notional", "margin"][caps.index(notional_cap)] if raw_size * entry > notional_cap else "risk",
    }


def ticket_id(now: dt.datetime, sequence: int, suffix: str = "") -> str:
    return f"HG-{now:%Y%m%d}-{sequence:02d}{suffix}"


def entry_ticket(tid: str, network: str, account: str, coin: str, side: str, mid: float, info: dict, equity: float, policy: dict,
                 params: dict, sz_decimals: int, now: dt.datetime, gross_scale: float = 1.0, taker_fee: float = TAKER_FEE_DEFAULT,
                 execution_override: dict | None = None) -> dict:
    p = {**DEFAULT_PARAMS, **(params or {})}
    limits = policy["limits"]
    is_long = side == "long"
    bound = float(limits["max_slippage_bps"]) / 10_000
    entry = mid * (1 + bound) if is_long else mid * (1 - bound)
    stop_distance = float(p["stop_atr_multiple"]) * info["atr"]
    stop = entry - stop_distance if is_long else entry + stop_distance
    sized = size_position(equity, float(limits["max_risk_per_trade_pct"]), entry, stop_distance, info["vol"], p, limits, sz_decimals, taker_fee=taker_fee, gross_scale=gross_scale)
    execution = {"style": p.get("execution_style", "taker"), "maker_offset_bps": float(p.get("maker_offset_bps", 1.0)), "maker_wait_s": int(p.get("maker_wait_s", 45))}
    execution.update({k: v for k, v in (execution_override or {}).items() if k in execution})
    return {
        "id": tid, "kind": "entry", "network": network, "account": account, "market": coin, "side": "buy" if is_long else "sell",
        "size": sized["size"], "entry": round(entry, 8), "tif": "Ioc", "reduce_only": False, "stop": round(stop, 8), "take_profit": None,
        "leverage": int(limits["max_leverage"]), "margin_mode": "cross", "notional_usd": sized["notional_usd"], "risk_usd": sized["risk_usd"],
        "equity_usd": round(equity, 2), "stressed_distance": sized["stressed_distance"], "slippage_bps": sized["slippage_bps"],
        "risk_pass_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "expires_at": (now + dt.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "limits_version": "autonomy.json", "origin": f"strategist:{STRATEGY_NAME}",
        "execution": execution,
        "engine": {"score": round(info["score"], 4), "z_momentum": round(info["z_momentum"], 3), "z_carry": round(info["z_carry"], 3),
                   "z_reversion": round(info["z_reversion"], 3), "atr": round(info["atr"], 8), "vol_annual": round(info["vol"], 4),
                   "binding_cap": sized["binding_cap"], "gross_scale": gross_scale, "taker_fee": taker_fee},
    }


def close_ticket(tid: str, network: str, account: str, coin: str, position_szi: float, mid: float, equity: float, policy: dict,
                 now: dt.datetime, reason: str) -> dict:
    limits = policy["limits"]
    size = abs(position_szi)
    return {
        "id": tid, "kind": "close", "network": network, "account": account, "market": coin, "side": "sell" if position_szi > 0 else "buy",
        "size": size, "entry": round(mid, 8), "tif": "Ioc", "reduce_only": True, "stop": None, "take_profit": None,
        "leverage": int(limits["max_leverage"]), "margin_mode": "cross", "notional_usd": round(size * mid, 2), "risk_usd": 0.0,
        "equity_usd": round(equity, 2), "stressed_distance": 0.0, "slippage_bps": float(limits["max_slippage_bps"]),
        "risk_pass_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "expires_at": (now + dt.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "limits_version": "autonomy.json", "origin": f"strategist:{STRATEGY_NAME}", "engine": {"reason": reason},
    }


def protect_ticket(tid: str, network: str, account: str, coin: str, position_szi: float, entry_px: float, atr_value: float, mid: float,
                   equity: float, policy: dict, params: dict, now: dt.datetime) -> dict:
    p = {**DEFAULT_PARAMS, **(params or {})}
    limits = policy["limits"]
    size = abs(position_szi)
    distance = float(p["stop_atr_multiple"]) * atr_value
    stop = entry_px - distance if position_szi > 0 else entry_px + distance
    if position_szi > 0 and stop >= mid:
        stop = mid - distance
    if position_szi < 0 and stop <= mid:
        stop = mid + distance
    return {
        "id": tid, "kind": "protect", "network": network, "account": account, "market": coin, "side": "sell" if position_szi > 0 else "buy",
        "size": size, "entry": round(entry_px, 8), "tif": "Gtc", "reduce_only": True, "stop": round(stop, 8), "take_profit": None,
        "leverage": int(limits["max_leverage"]), "margin_mode": "cross", "notional_usd": round(size * entry_px, 2), "risk_usd": round(size * distance, 2),
        "equity_usd": round(equity, 2), "stressed_distance": round(distance, 8), "slippage_bps": float(limits["max_slippage_bps"]),
        "risk_pass_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "expires_at": (now + dt.timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "limits_version": "autonomy.json", "origin": f"strategist:{STRATEGY_NAME}", "engine": {"reason": "position without a resting stop"},
    }
