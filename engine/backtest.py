"""Event-driven backtest of the systematic engine on candles of any bar size. Stdlib only.

Fills happen at the next bar's open with slippage and fees (blended maker/taker under
maker-first, a stated assumption), stops are checked against each bar's high and low
and fill worse than the trigger, funding accrues per bar from the exchange's hourly
history, the drawdown risk ladder scales the budget exactly as the gate does, and the
report is a distribution, not a headline. Parameters are fixed, not fitted; the
in-sample / out-of-sample split and the recent window exist so the reader can see
whether later periods resemble earlier ones.
"""

from __future__ import annotations

import json
import math
import statistics

from engine.portfolio import size_position
from engine.risk import ladder_scale
from engine.signals import bars_for, combine, factors_at, merged, precompute_series, regime_at

HOUR_MS = 3_600_000


class Position:
    __slots__ = ("coin", "side", "size", "entry", "stop", "opened_t", "entry_fee", "funding_paid", "opened_index")

    def __init__(self, coin, side, size, entry, stop, opened_t, entry_fee, opened_index):
        self.coin, self.side, self.size, self.entry, self.stop = coin, side, size, entry, stop
        self.opened_t, self.entry_fee, self.funding_paid, self.opened_index = opened_t, entry_fee, 0.0, opened_index

    def pnl_at(self, px: float) -> float:
        sign = 1.0 if self.side == "long" else -1.0
        return sign * (px - self.entry) * self.size


def align(bars_by_coin: dict[str, list[dict]]) -> tuple[list[int], dict[str, dict[int, int]]]:
    """Shared timeline and, per coin, a map from bar time to its index."""
    times = sorted({b["t"] for bars in bars_by_coin.values() for b in bars})
    index = {coin: {b["t"]: i for i, b in enumerate(bars)} for coin, bars in bars_by_coin.items()}
    return times, index


def funding_lookup(funding_by_coin: dict[str, list[dict]]) -> dict[str, dict[int, float]]:
    out = {}
    for coin, rows in funding_by_coin.items():
        out[coin] = {(r["t"] // HOUR_MS) * HOUR_MS: r["rate"] for r in rows}
    return out


def run_backtest(bars_by_coin: dict[str, list[dict]], funding_by_coin: dict[str, list[dict]], limits: dict, params: dict | None = None,
                 initial_equity: float = 10_000.0, taker_fee: float = 0.00045, sz_decimals: dict[str, int] | None = None,
                 btc_coin: str = "BTC", oi_by_coin: dict[str, list[tuple[int, float]]] | None = None) -> dict:
    p = merged(params)
    bh = float(p["bar_hours"])
    bar_ms = int(bh * HOUR_MS)
    sz_decimals = sz_decimals or {}
    series = {coin: precompute_series(bars, p) for coin, bars in bars_by_coin.items()}
    times, index = align(bars_by_coin)
    funding = funding_lookup(funding_by_coin)
    slip = float(limits["max_slippage_bps"]) / 10_000
    max_positions = int(limits["max_positions"])
    ladder = limits.get("risk_ladder")
    enter_th, exit_th = float(p["entry_threshold"]), float(p["exit_threshold"])
    max_hold_ms = int(p["max_hold_hours"]) * HOUR_MS
    min_hold_ms = int(p["min_hold_hours"]) * HOUR_MS
    decision_every_ms = max(bar_ms, bars_for(p["decision_interval_hours"], bh) * bar_ms)
    maker_rate = float(p.get("maker_fill_rate", 0.0)) if p.get("execution_style") == "maker-first" else 0.0
    entry_fee_rate = maker_rate * float(p.get("maker_fee", taker_fee)) + (1.0 - maker_rate) * taker_fee
    lookback_hours = int(p["carry_lookback_hours"])

    equity = initial_equity
    cash = initial_equity
    peak = initial_equity
    positions: dict[str, Position] = {}
    trades: list[dict] = []
    curve: list[tuple[int, float]] = []
    fees_paid = funding_total = 0.0
    pending: list[dict] = []
    signals_log: list[dict] = []
    ladder_hits = 0

    def mark(t: int) -> float:
        total = cash
        for pos in positions.values():
            i = index[pos.coin].get(t)
            if i is not None:
                total += pos.pnl_at(bars_by_coin[pos.coin][i]["c"])
        return total

    def close_position(pos: Position, px: float, t: int, reason: str, fill_fee: float) -> None:
        nonlocal cash, fees_paid
        gross = pos.pnl_at(px)
        fees = pos.entry_fee + fill_fee
        net = gross - fees - pos.funding_paid
        cash += gross - fill_fee
        fees_paid += fill_fee
        trades.append({"coin": pos.coin, "side": pos.side, "entry": pos.entry, "exit": px, "size": pos.size, "opened_t": pos.opened_t, "closed_t": t,
                       "hours": (t - pos.opened_t) / HOUR_MS, "gross": gross, "fees": fees, "funding": pos.funding_paid, "net": net, "reason": reason})
        del positions[pos.coin]

    for k, t in enumerate(times):
        scale, _ = ladder_scale(peak, equity, ladder)
        if scale < 1.0:
            ladder_hits += 1
        for order in pending:
            coin = order["coin"]
            i = index[coin].get(t)
            if i is None:
                continue
            bar = bars_by_coin[coin][i]
            if order["action"] == "close" and coin in positions:
                pos = positions[coin]
                px = bar["o"] * (1 - slip) if pos.side == "long" else bar["o"] * (1 + slip)
                close_position(pos, px, t, order["reason"], px * pos.size * taker_fee)
            elif order["action"] == "open" and coin not in positions and len(positions) < max_positions:
                entry_slip = slip * (1.0 - maker_rate)
                px = bar["o"] * (1 + entry_slip) if order["side"] == "long" else bar["o"] * (1 - entry_slip)
                distance = float(p["stop_atr_multiple"]) * order["atr"]
                sized = size_position(equity, float(limits["max_risk_per_trade_pct"]), px, distance, order["vol"], p, limits,
                                      sz_decimals.get(coin, 2), taker_fee, order["gross_scale"] * scale)
                if sized["size"] <= 0 or sized["notional_usd"] < 10:
                    continue
                fee = sized["notional_usd"] * entry_fee_rate
                cash -= fee
                fees_paid += fee
                stop = px - distance if order["side"] == "long" else px + distance
                positions[coin] = Position(coin, order["side"], sized["size"], px, stop, t, fee, k)
        pending = []

        for coin in list(positions):
            pos = positions[coin]
            i = index[coin].get(t)
            if i is None:
                continue
            bar = bars_by_coin[coin][i]
            hit = bar["l"] <= pos.stop if pos.side == "long" else bar["h"] >= pos.stop
            if hit and pos.opened_t < t:
                px = pos.stop * (1 - slip) if pos.side == "long" else pos.stop * (1 + slip)
                close_position(pos, px, t, "stop", px * pos.size * taker_fee)
                continue
            hourly = funding.get(coin, {})
            rate = sum(hourly.get(t + h * HOUR_MS, 0.0) for h in range(int(bh)))
            if rate:
                paid = rate * pos.size * bar["c"] * (1 if pos.side == "long" else -1)
                pos.funding_paid += paid
                cash -= paid
                funding_total += paid

        equity = mark(t)
        peak = max(peak, equity)
        curve.append((t, equity))
        if equity <= 0:
            break
        if t % decision_every_ms != 0:
            continue

        factors = {}
        for coin, s in series.items():
            i = index[coin].get(t)
            if i is None:
                continue
            rates = [funding.get(coin, {}).get(t - h * HOUR_MS) for h in range(lookback_hours)]
            f = factors_at(s, i, [r for r in rates if r is not None], p, (oi_by_coin or {}).get(coin))
            if f is not None:
                factors[coin] = f
        if len(factors) < 3:
            continue
        scored = combine(factors, p)
        btc_i = index.get(btc_coin, {}).get(t)
        reg = regime_at(series[btc_coin], btc_i, p) if btc_i is not None else {"gross_scale": 1.0, "long_bias": 0.0}

        for coin, pos in positions.items():
            info = scored.get(coin)
            sign = 1.0 if pos.side == "long" else -1.0
            if info is None:
                pending.append({"action": "close", "coin": coin, "reason": "no signal"})
            elif t - pos.opened_t < min_hold_ms:
                continue
            elif info["score"] * sign < exit_th:
                pending.append({"action": "close", "coin": coin, "reason": "signal"})
            elif t - pos.opened_t > max_hold_ms:
                pending.append({"action": "close", "coin": coin, "reason": "max hold"})
        closing = {o["coin"] for o in pending}
        slots = max_positions - (len(positions) - len(closing))
        long_cap = slots if reg["long_bias"] >= 0 else slots // 2
        short_cap = slots if reg["long_bias"] <= 0 else slots // 2
        longs = shorts = 0
        for coin, info in sorted(scored.items(), key=lambda kv: -abs(kv[1]["score"])):
            if longs + shorts >= slots:
                break
            if coin in positions or coin in closing:
                continue
            if info["score"] >= enter_th and longs < long_cap:
                pending.append({"action": "open", "coin": coin, "side": "long", "atr": info["atr"], "vol": info["vol"], "gross_scale": reg["gross_scale"]})
                longs += 1
            elif info["score"] <= -enter_th and shorts < short_cap:
                pending.append({"action": "open", "coin": coin, "side": "short", "atr": info["atr"], "vol": info["vol"], "gross_scale": reg["gross_scale"]})
                shorts += 1
        if k % max(1, int(24 / bh)) == 0:
            signals_log.append({"t": t, "regime": reg, "top": sorted(((c, round(v["score"], 2)) for c, v in scored.items()), key=lambda x: -abs(x[1]))[:5]})

    if times:
        last_t = times[-1]
        for coin in list(positions):
            pos = positions[coin]
            i = index[coin].get(last_t)
            if i is not None:
                px = bars_by_coin[coin][i]["c"]
                close_position(pos, px, last_t, "end of data", px * pos.size * taker_fee)
        curve[-1] = (last_t, cash)

    return {"initial_equity": initial_equity, "final_equity": cash, "trades": trades, "curve": curve, "fees_paid": fees_paid,
            "funding_paid": funding_total, "params": p, "limits": limits, "signals_log": signals_log, "bar_hours": bh,
            "ladder_bars": ladder_hits}


def summarise(result: dict, split: float = 0.6, recent_days: int = 30) -> dict:
    curve = result["curve"]
    trades = result["trades"]
    bh = float(result.get("bar_hours") or 1.0)
    if len(curve) < 2:
        return {"error": "not enough data"}
    bars_per_year = 24 * 365 / bh

    def stats(segment: list[tuple[int, float]], seg_trades: list[dict]) -> dict:
        eq = [e for _, e in segment]
        rets = [math.log(b / a) for a, b in zip(eq[:-1], eq[1:]) if a > 0 and b > 0]
        hours = max(1, len(segment) - 1) * bh
        total = eq[-1] / eq[0] - 1 if eq[0] > 0 else 0.0
        vol = statistics.pstdev(rets) * math.sqrt(bars_per_year) if len(rets) > 1 else 0.0
        mean = statistics.fmean(rets) * bars_per_year if rets else 0.0
        peak, max_dd = eq[0], 0.0
        for e in eq:
            peak = max(peak, e)
            max_dd = min(max_dd, e / peak - 1 if peak > 0 else 0.0)
        wins = [t["net"] for t in seg_trades if t["net"] > 0]
        losses = [t["net"] for t in seg_trades if t["net"] <= 0]
        return {
            "start": segment[0][0], "end": segment[-1][0], "days": round(hours / 24, 1), "total_return_pct": round(100 * total, 2),
            "annualised_return_pct": round(100 * mean, 2), "annualised_vol_pct": round(100 * vol, 2),
            "sharpe": round(mean / vol, 2) if vol > 0 else 0.0, "max_drawdown_pct": round(100 * max_dd, 2),
            "trades": len(seg_trades), "win_rate_pct": round(100 * len(wins) / len(seg_trades), 1) if seg_trades else 0.0,
            "avg_win": round(statistics.fmean(wins), 2) if wins else 0.0, "avg_loss": round(statistics.fmean(losses), 2) if losses else 0.0,
            "profit_factor": round(sum(wins) / -sum(losses), 2) if losses and sum(losses) < 0 else None,
            "fees": round(sum(t["fees"] for t in seg_trades), 2), "funding": round(sum(t["funding"] for t in seg_trades), 2),
            "exits": {reason: sum(1 for t in seg_trades if t["reason"] == reason) for reason in sorted({t["reason"] for t in seg_trades})},
            "avg_hold_hours": round(statistics.fmean(t["hours"] for t in seg_trades), 1) if seg_trades else 0.0,
        }

    cut = int(len(curve) * split)
    cut_t = curve[cut][0]
    in_sample = stats(curve[: cut + 1], [t for t in trades if t["closed_t"] <= cut_t])
    out_sample = stats(curve[cut:], [t for t in trades if t["closed_t"] > cut_t])
    overall = stats(curve, trades)
    recent_from = curve[-1][0] - recent_days * 24 * HOUR_MS
    recent_curve = [c for c in curve if c[0] >= recent_from] or curve[-2:]
    recent = stats(recent_curve, [t for t in trades if t["closed_t"] >= recent_from])
    return {"overall": overall, "in_sample": in_sample, "out_of_sample": out_sample, "recent": recent, "bar_hours": bh,
            "ladder_bars": result.get("ladder_bars", 0),
            "note": "fixed parameters, no optimisation; the split shows whether the second period resembles the first, not a forecast"}


def daily_returns(result: dict) -> dict[str, float]:
    """Calendar-day log returns from the curve, for correlation between strategies."""
    by_day: dict[int, float] = {}
    for t, e in result["curve"]:
        by_day[int(t // (24 * HOUR_MS))] = e
    days = sorted(by_day)
    out = {}
    for a, b in zip(days[:-1], days[1:]):
        if by_day[a] > 0 and by_day[b] > 0:
            out[str(b)] = math.log(by_day[b] / by_day[a])
    return out


def correlation(a: dict[str, float], b: dict[str, float]) -> float | None:
    keys = sorted(set(a) & set(b))
    if len(keys) < 10:
        return None
    xs, ys = [a[k] for k in keys], [b[k] for k in keys]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sx, sy = statistics.pstdev(xs), statistics.pstdev(ys)
    if sx <= 1e-9 * max(abs(mx), 1e-3) or sy <= 1e-9 * max(abs(my), 1e-3):
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (len(keys) * sx * sy)


def render(summary: dict) -> str:
    lines = []
    for label in ("overall", "in_sample", "out_of_sample", "recent"):
        s = summary[label]
        lines.append(f"{label:>14}: {s['days']}d  return {s['total_return_pct']:+.2f}%  ann {s['annualised_return_pct']:+.1f}%  vol {s['annualised_vol_pct']:.1f}%  "
                     f"sharpe {s['sharpe']}  maxDD {s['max_drawdown_pct']:.2f}%  trades {s['trades']}  win {s['win_rate_pct']}%  "
                     f"PF {s['profit_factor']}  fees {s['fees']}  funding {s['funding']}  hold {s['avg_hold_hours']}h  exits {s['exits']}")
    lines.append(f"bars of {summary.get('bar_hours', 1)}h; risk ladder active on {summary.get('ladder_bars', 0)} bars")
    lines.append(summary["note"])
    return "\n".join(lines)


def save(result: dict, summary: dict, path: str) -> None:
    step = max(1, int(24 / float(result.get("bar_hours") or 1)))
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"summary": summary, "trades": result["trades"], "curve": result["curve"][::step],
                   "params": result["params"], "limits": result["limits"], "signals_log": result["signals_log"]}, handle, indent=1)
