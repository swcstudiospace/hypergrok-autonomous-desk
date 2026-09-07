"""Factor signals on candles of any bar size. Stdlib only, deterministic, no look-ahead.

Windows are written in hours in `params` and converted to bars through `bar_hours`
(1 for the hourly engine, 4 for the long-history review), so one rule set can be
scored on both. Series are precomputed once per coin so that the live engine and
the backtester score a bar with the same arithmetic: `factors_at(series, t)` uses
only bars up to and including index t.

Factors: momentum (vol-normalised multi-horizon return), carry (funding paid to
hold), reversion (distance below a short EMA in ATR units), breakout (close beyond
the prior N-bar range in ATR units) and oi_change (open-interest change, only where
an OI history exists; the engine records one). Unweighted factors cost nothing.
"""

from __future__ import annotations

import math

HOURS_PER_YEAR = 24 * 365

DEFAULT_PARAMS = {
    "bar_hours": 1,
    "mom_fast_hours": 48,
    "mom_slow_hours": 168,
    "mr_ema_hours": 24,
    "atr_hours": 24,
    "vol_span_hours": 48,
    "carry_lookback_hours": 72,
    "breakout_hours": 96,
    "oi_change_hours": 24,
    "weights": {"momentum": 0.5, "carry": 0.3, "reversion": 0.2, "breakout": 0.0, "oi_change": 0.0},
    "entry_threshold": 1.0,
    "exit_threshold": 0.0,
    "stop_atr_multiple": 3.0,
    "max_hold_hours": 168,
    "min_hold_hours": 24,
    "decision_interval_hours": 4,
    "target_daily_vol_pct": 1.0,
    "regime_vol_percentile_cut": 0.85,
    "regime_trend_hours": 96,
    "min_bars": 200,
    "execution_style": "maker-first",
    "maker_offset_bps": 1.0,
    "maker_wait_s": 45,
    "maker_fee": 0.00015,
    "maker_fill_rate": 0.5,
}

FACTOR_NAMES = ("momentum", "carry", "reversion", "breakout", "oi_change")


def merged(params: dict | None) -> dict:
    p = {**DEFAULT_PARAMS, **(params or {})}
    p["weights"] = {**DEFAULT_PARAMS["weights"], **(p.get("weights") or {})}
    return p


def bars_for(hours: float, bar_hours: float) -> int:
    return max(1, int(round(float(hours) / max(float(bar_hours), 1e-9))))


def log_return(a: float, b: float) -> float:
    return math.log(b / a) if a > 0 and b > 0 else 0.0


def precompute_series(bars: list[dict], params: dict | None = None) -> dict:
    """Rolling ATR, EWMA annualised vol, short EMA and prior-range extremes for every bar, using only past bars."""
    p = merged(params)
    bh = float(p["bar_hours"])
    n = len(bars)
    closes = [b["c"] for b in bars]
    atr_n, span, ema_n, brk_n = bars_for(p["atr_hours"], bh), bars_for(p["vol_span_hours"], bh), bars_for(p["mr_ema_hours"], bh), bars_for(p["breakout_hours"], bh)
    true_ranges = [0.0] * n
    for i in range(1, n):
        prev_c, cur = closes[i - 1], bars[i]
        true_ranges[i] = max(cur["h"] - cur["l"], abs(cur["h"] - prev_c), abs(cur["l"] - prev_c))
    atr_series = [0.0] * n
    window_sum = 0.0
    for i in range(1, n):
        window_sum += true_ranges[i]
        if i > atr_n:
            window_sum -= true_ranges[i - atr_n]
        count = min(i, atr_n)
        atr_series[i] = window_sum / count if count else 0.0
    alpha_v = 2.0 / (span + 1)
    vol_series = [0.0] * n
    var = 0.0
    per_year = HOURS_PER_YEAR / bh
    for i in range(1, n):
        r = log_return(closes[i - 1], closes[i])
        var = r * r if i == 1 else alpha_v * r * r + (1 - alpha_v) * var
        vol_series[i] = math.sqrt(var * per_year)
    alpha_e = 2.0 / (ema_n + 1)
    ema_series = [0.0] * n
    if n:
        ema_series[0] = closes[0]
        for i in range(1, n):
            ema_series[i] = alpha_e * closes[i] + (1 - alpha_e) * ema_series[i - 1]
    prior_high, prior_low = [0.0] * n, [0.0] * n
    for i in range(1, n):
        window = bars[max(0, i - brk_n):i]
        prior_high[i] = max(b["h"] for b in window)
        prior_low[i] = min(b["l"] for b in window)
    return {"t": [b["t"] for b in bars], "close": closes, "atr": atr_series, "vol": vol_series, "ema": ema_series,
            "prior_high": prior_high, "prior_low": prior_low, "bar_hours": bh}


def momentum_at(closes: list[float], t: int, fast: int, slow: int) -> float:
    if t < slow:
        return 0.0
    return 0.5 * log_return(closes[t - fast], closes[t]) + 0.5 * log_return(closes[t - slow], closes[t])


def reversion_at(series: dict, t: int) -> float:
    """Distance of the close below its short EMA in ATR units: positive means stretched down (buy)."""
    atr_value = series["atr"][t]
    if atr_value <= 0:
        return 0.0
    return (series["ema"][t] - series["close"][t]) / atr_value


def breakout_at(series: dict, t: int) -> float:
    """Close beyond the prior range in ATR units: positive above the prior high, negative below the prior low, else 0."""
    atr_value = series["atr"][t]
    if atr_value <= 0 or t < 1:
        return 0.0
    close = series["close"][t]
    if close > series["prior_high"][t]:
        return (close - series["prior_high"][t]) / atr_value
    if close < series["prior_low"][t]:
        return (close - series["prior_low"][t]) / atr_value
    return 0.0


def carry(funding_rates: list[float]) -> float:
    """Negative of the mean recent hourly funding, annualised: positive means longs are paid to hold."""
    if not funding_rates:
        return 0.0
    return -sum(funding_rates) / len(funding_rates) * HOURS_PER_YEAR


def oi_change(oi_points: list[tuple[int, float]], t_ms: int, hours: float) -> float | None:
    """Log change in open interest over the window ending at t_ms, or None when the history does not cover it."""
    if not oi_points:
        return None
    now_val, then_val = None, None
    target = t_ms - int(hours * 3_600_000)
    for stamp, value in oi_points:
        if stamp <= t_ms:
            now_val = value
        if stamp <= target:
            then_val = value
    if now_val is None or then_val is None or now_val <= 0 or then_val <= 0:
        return None
    return math.log(now_val / then_val)


def factors_at(series: dict, t: int, funding_rates: list[float], params: dict | None = None, oi_points: list[tuple[int, float]] | None = None) -> dict | None:
    p = merged(params)
    bh = float(series.get("bar_hours") or p["bar_hours"])
    if t < bars_for(p["min_bars"] * p["bar_hours"], bh) or t >= len(series["close"]):
        return None
    atr_value, vol = series["atr"][t], series["vol"][t]
    if atr_value <= 0 or vol <= 0:
        return None
    lookback = int(p["carry_lookback_hours"])
    out = {
        "close": series["close"][t], "atr": atr_value, "vol": vol,
        "raw_momentum": momentum_at(series["close"], t, bars_for(p["mom_fast_hours"], bh), bars_for(p["mom_slow_hours"], bh)) / max(vol, 1e-6),
        "raw_carry": carry(funding_rates[-lookback:]),
        "raw_reversion": reversion_at(series, t),
        "raw_breakout": breakout_at(series, t),
    }
    change = oi_change(oi_points or [], series["t"][t], float(p["oi_change_hours"]))
    out["raw_oi_change"] = change if change is not None else 0.0
    out["oi_available"] = change is not None
    return out


def zscores(values: dict[str, float]) -> dict[str, float]:
    names = list(values)
    if len(names) < 3:
        return {n: 0.0 for n in names}
    mean = sum(values.values()) / len(names)
    var = sum((values[n] - mean) ** 2 for n in names) / (len(names) - 1)
    sd = math.sqrt(var)
    if sd <= 1e-12:
        return {n: 0.0 for n in names}
    return {n: max(-3.0, min(3.0, (values[n] - mean) / sd)) for n in names}


def combine(factors_by_coin: dict[str, dict], params: dict | None = None) -> dict[str, dict]:
    """Cross-sectional z-scores of each weighted factor, combined into one score per coin.

    A factor with weight 0 is not computed into the score. `oi_change` counts only
    for coins whose OI history covers the window; for the others its weight is
    renormalised away so a missing history is never a hidden zero.
    """
    p = merged(params)
    w = p["weights"]
    zs = {name: zscores({c: f[f"raw_{name}"] for c, f in factors_by_coin.items()}) for name in FACTOR_NAMES if w.get(name, 0.0)}
    out = {}
    for coin, f in factors_by_coin.items():
        active = {name: w[name] for name in zs if name != "oi_change" or f.get("oi_available")}
        total = sum(active.values()) or 1.0
        score = sum(zs[name][coin] * weight / total for name, weight in active.items()) * sum(w[name] for name in zs)
        out[coin] = {**f, "score": score, **{f"z_{name}": zs[name][coin] if name in zs else 0.0 for name in FACTOR_NAMES}}
    return out


def percentile_rank(values: list[float], value: float) -> float:
    if not values:
        return 0.5
    return sum(1 for v in values if v <= value) / len(values)


def regime_at(btc_series: dict, t: int, params: dict | None = None) -> dict:
    """Regime from BTC at bar t: trend sign over the slow window; current vol against its own sampled history."""
    p = merged(params)
    bh = float(btc_series.get("bar_hours") or p["bar_hours"])
    trend_n, span = bars_for(p["regime_trend_hours"], bh), bars_for(p["vol_span_hours"], bh)
    closes, vols = btc_series["close"], btc_series["vol"]
    if t < trend_n + span + 10:
        return {"trend": 0.0, "vol_pct": 0.5, "gross_scale": 1.0, "long_bias": 0.0}
    trend = log_return(closes[t - trend_n], closes[t])
    step = max(1, t // 200)
    history = [vols[i] for i in range(span, t + 1, step)]
    vol_pct = percentile_rank(history, vols[t])
    gross_scale = 0.5 if vol_pct >= float(p["regime_vol_percentile_cut"]) else 1.0
    return {"trend": trend, "vol_pct": vol_pct, "gross_scale": gross_scale, "long_bias": 1.0 if trend > 0 else -1.0}


def score_universe(bars_by_coin: dict[str, list[dict]], funding_by_coin: dict[str, list[float]], params: dict | None = None,
                   oi_by_coin: dict[str, list[tuple[int, float]]] | None = None) -> dict[str, dict]:
    """Live path: score every coin on its last closed bar."""
    factors = {}
    for coin, bars in bars_by_coin.items():
        series = precompute_series(bars, params)
        f = factors_at(series, len(bars) - 1, funding_by_coin.get(coin, []), params, (oi_by_coin or {}).get(coin))
        if f is not None:
            factors[coin] = f
    return combine(factors, params)


def regime(btc_bars: list[dict], params: dict | None = None) -> dict:
    series = precompute_series(btc_bars, params)
    return regime_at(series, len(btc_bars) - 1, params)
