"""Dynamic universe: the liquid perps the engine is allowed to look at. Stdlib only."""

from __future__ import annotations

import json
import os
import time

DEFAULT_FLOORS = {
    "max_universe": 20,
    "min_day_volume_usd": 20_000_000,
    "min_open_interest_usd": 20_000_000,
    "min_max_leverage": 5,
    "denylist": [],
}


def rank_universe(rows: list[dict], floors: dict | None = None) -> list[dict]:
    """Rank live asset contexts by open-interest notional, keep the ones above the floors.

    Ranking by open interest rather than volume favours markets where positions
    actually rest; volume alone is gamed by wash trading on new listings.
    """
    cfg = {**DEFAULT_FLOORS, **(floors or {})}
    deny = {name.upper() for name in cfg.get("denylist") or []}
    kept = []
    for row in rows:
        if row.get("delisted") or row["coin"].upper() in deny:
            continue
        oi_usd = row["openInterest"] * row["markPx"]
        if row["dayNtlVlm"] < cfg["min_day_volume_usd"] or oi_usd < cfg["min_open_interest_usd"]:
            continue
        if row["maxLeverage"] < cfg["min_max_leverage"]:
            continue
        kept.append({**row, "oiUsd": oi_usd})
    kept.sort(key=lambda r: (-r["oiUsd"], -r["dayNtlVlm"], r["coin"]))
    return kept[: int(cfg["max_universe"])]


def write_universe(desk_root: str, ranked: list[dict], network: str) -> str:
    path = os.path.join(desk_root, "autonomy", "universe.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    record = {
        "network": network,
        "written_at_ms": int(time.time() * 1000),
        "coins": [r["coin"] for r in ranked],
        "detail": [{"coin": r["coin"], "oiUsd": round(r["oiUsd"], 2), "dayNtlVlm": round(r["dayNtlVlm"], 2), "maxLeverage": r["maxLeverage"], "szDecimals": r["szDecimals"]} for r in ranked],
    }
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
    return path


def read_universe(desk_root: str) -> dict | None:
    path = os.path.join(desk_root, "autonomy", "universe.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return None
