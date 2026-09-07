"""Hyperliquid public reads for the engine, with a file cache. Stdlib only.

Every function returns plain Python structures and raises `DataError` when a read
is unavailable. The engine treats that as a verdict, never as an empty market.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

INFO_URL = {
    "mainnet": "https://api.hyperliquid.xyz/info",
    "testnet": "https://api.hyperliquid-testnet.xyz/info",
}
HOUR_MS = 3_600_000
MAX_CANDLES = 5000


class DataError(Exception):
    pass


RETRY_STATUS = (429, 502, 503, 504)
RETRY_WAITS = (2.0, 5.0, 12.0, 30.0)


def post_info(network: str, payload: dict, timeout: float = 15.0):
    """One info call. Rate limits and gateway errors are retried with backoff; anything else is a DataError."""
    request = urllib.request.Request(
        INFO_URL[network],
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "hypergrok-engine/1"},
    )
    last: Exception | None = None
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in RETRY_STATUS or attempt == len(RETRY_WAITS):
                break
            time.sleep(RETRY_WAITS[attempt])
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = exc
            break
    raise DataError(f"{payload.get('type')} on {network} unavailable: {last}") from last


def meta_and_ctxs(network: str) -> list[dict]:
    payload = post_info(network, {"type": "metaAndAssetCtxs"})
    if not isinstance(payload, list) or len(payload) != 2:
        raise DataError("metaAndAssetCtxs returned an unexpected shape")
    meta, ctxs = payload
    universe = meta.get("universe") or []
    if len(universe) != len(ctxs):
        raise DataError("meta.universe and asset contexts differ in length")
    rows = []
    for asset, ctx in zip(universe, ctxs):
        try:
            rows.append({
                "coin": asset["name"],
                "szDecimals": int(asset["szDecimals"]),
                "maxLeverage": int(asset["maxLeverage"]),
                "delisted": bool(asset.get("isDelisted")),
                "markPx": float(ctx["markPx"]),
                "midPx": float(ctx["midPx"]) if ctx.get("midPx") else float(ctx["markPx"]),
                "oraclePx": float(ctx["oraclePx"]),
                "funding": float(ctx["funding"]),
                "openInterest": float(ctx["openInterest"]),
                "dayNtlVlm": float(ctx["dayNtlVlm"]),
                "prevDayPx": float(ctx["prevDayPx"]),
            })
        except (KeyError, TypeError, ValueError) as exc:
            raise DataError(f"asset context for {asset.get('name')} is malformed: {exc}") from exc
    return rows


def all_mids(network: str) -> dict[str, float]:
    payload = post_info(network, {"type": "allMids"})
    if not isinstance(payload, dict) or not payload:
        raise DataError("allMids returned nothing")
    return {k: float(v) for k, v in payload.items()}


def candles(network: str, coin: str, interval: str, start_ms: int, end_ms: int) -> list[dict]:
    payload = post_info(network, {"type": "candleSnapshot", "req": {"coin": coin, "interval": interval, "startTime": start_ms, "endTime": end_ms}})
    if not isinstance(payload, list):
        raise DataError(f"candleSnapshot for {coin} returned an unexpected shape")
    out = []
    for row in payload:
        try:
            out.append({"t": int(row["t"]), "o": float(row["o"]), "h": float(row["h"]), "l": float(row["l"]), "c": float(row["c"]), "v": float(row["v"])})
        except (KeyError, TypeError, ValueError) as exc:
            raise DataError(f"candle for {coin} is malformed: {exc}") from exc
    out.sort(key=lambda r: r["t"])
    return out


def funding_history(network: str, coin: str, start_ms: int, end_ms: int | None = None) -> list[dict]:
    out: list[dict] = []
    cursor = start_ms
    for _ in range(400):
        payload = post_info(network, {"type": "fundingHistory", "coin": coin, "startTime": cursor, **({"endTime": end_ms} if end_ms else {})})
        if not isinstance(payload, list):
            raise DataError(f"fundingHistory for {coin} returned an unexpected shape")
        if not payload:
            break
        for row in payload:
            try:
                out.append({"t": int(row["time"]), "rate": float(row["fundingRate"])})
            except (KeyError, TypeError, ValueError) as exc:
                raise DataError(f"funding row for {coin} is malformed: {exc}") from exc
        last = int(payload[-1]["time"])
        if last <= cursor or len(payload) < 100:
            break
        cursor = last + 1
    out.sort(key=lambda r: r["t"])
    return out


def clearinghouse_state(network: str, account: str) -> dict:
    payload = post_info(network, {"type": "clearinghouseState", "user": account})
    if not isinstance(payload, dict) or "marginSummary" not in payload:
        raise DataError("clearinghouseState is not a usable account read")
    return payload


def frontend_open_orders(network: str, account: str) -> list[dict]:
    payload = post_info(network, {"type": "frontendOpenOrders", "user": account})
    if not isinstance(payload, list):
        raise DataError("frontendOpenOrders is not a usable read")
    return payload


def l2_depth(network: str, coin: str, bps: float = 10.0) -> dict:
    """USD depth within `bps` of the mid on each side of the book, from one l2Book read."""
    payload = post_info(network, {"type": "l2Book", "coin": coin})
    levels = (payload or {}).get("levels") or []
    if len(levels) != 2 or not levels[0] or not levels[1]:
        raise DataError(f"l2Book for {coin} is empty or malformed")
    try:
        best_bid, best_ask = float(levels[0][0]["px"]), float(levels[1][0]["px"])
    except (KeyError, TypeError, ValueError) as exc:
        raise DataError(f"l2Book for {coin} is malformed: {exc}") from exc
    mid = (best_bid + best_ask) / 2
    band = mid * bps / 10_000
    bid_usd = sum(float(l["px"]) * float(l["sz"]) for l in levels[0] if float(l["px"]) >= mid - band)
    ask_usd = sum(float(l["px"]) * float(l["sz"]) for l in levels[1] if float(l["px"]) <= mid + band)
    return {"mid": mid, "bid_usd": bid_usd, "ask_usd": ask_usd, "spread_bps": (best_ask - best_bid) / mid * 10_000, "bps": bps}


def record_oi(directory: str, network: str, rows: list[dict], stamp_ms: int) -> str:
    """Append one open-interest snapshot per coin; the engine calls this on every universe refresh."""
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"oi-{network}.jsonl")
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"t": stamp_ms, "oi_usd": {r["coin"]: round(r["openInterest"] * r["markPx"], 2) for r in rows if not r.get("delisted")}}) + "\n")
    return path


def load_oi(directory: str, network: str) -> dict[str, list[tuple[int, float]]]:
    path = os.path.join(directory, f"oi-{network}.jsonl")
    out: dict[str, list[tuple[int, float]]] = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            for coin, value in (row.get("oi_usd") or {}).items():
                out.setdefault(coin, []).append((int(row["t"]), float(value)))
    for coin in out:
        out[coin].sort()
    return out


class CandleCache:
    """Hourly candles per coin on disk, extended incrementally, never invented."""

    def __init__(self, directory: str, network: str, interval: str = "1h"):
        self.directory = directory
        self.network = network
        self.interval = interval
        os.makedirs(directory, exist_ok=True)

    def path(self, coin: str) -> str:
        return os.path.join(self.directory, f"{self.network}-{coin}-{self.interval}.json")

    def load(self, coin: str) -> list[dict]:
        path = self.path(coin)
        if not os.path.exists(path):
            return []
        try:
            with open(path, encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, json.JSONDecodeError):
            return []

    def save(self, coin: str, rows: list[dict]) -> None:
        with open(self.path(coin), "w", encoding="utf-8") as handle:
            json.dump(rows, handle)

    def refresh(self, coin: str, lookback_hours: int, now_ms: int | None = None) -> list[dict]:
        now_ms = now_ms or int(time.time() * 1000)
        have = self.load(coin)
        start = now_ms - lookback_hours * HOUR_MS
        if have and have[-1]["t"] >= start:
            fetched = candles(self.network, coin, self.interval, have[-1]["t"], now_ms)
            merged = {row["t"]: row for row in have}
            merged.update({row["t"]: row for row in fetched})
            rows = [merged[t] for t in sorted(merged)]
        else:
            rows = candles(self.network, coin, self.interval, start, now_ms)
        rows = [row for row in rows if row["t"] >= start]
        self.save(coin, rows)
        return rows
