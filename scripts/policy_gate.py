#!/usr/bin/env python3
"""The autonomous desk's approval gate. Stdlib Python only.

Replaces the human "approve <ticket id>" line with a deterministic check of a
Risk Manager ticket against the user's written autonomy policy, the desk's own
ceilings, live account state and the send ledger. A PASS writes a signed
approval file next to the ticket; `desk_send.py` and the Claude Code hook refuse
any send that does not carry one.

Usage:
  policy_gate.py check  --desk-root DIR --ticket proposals/HG-...ticket.json
                        [--state clearinghouseState.json --orders frontendOpenOrders.json]
                        [--now 2026-09-07T14:00:00Z] [--json]
  policy_gate.py verify --desk-root DIR --ticket ... [--now ...]
  policy_gate.py policy --desk-root DIR            (validate autonomy.json only)

Exit 0 on PASS, 1 on FAIL, 2 on a usage or input error.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine.risk import ladder_scale, update_peak, validate_ladder  # noqa: E402

POLICY_FILE = "autonomy.json"
STATE_DIR = "autonomy"
HALT_FILE = "HALT"
GATE_KEY_FILE = "gate.key"
SENDS_LEDGER = "sends.jsonl"
EVENTS_LOG = "events.jsonl"
APPROVAL_TTL_MINUTES = 10

INFO_URL = {
    "mainnet": "https://api.hyperliquid.xyz/info",
    "testnet": "https://api.hyperliquid-testnet.xyz/info",
}

# Ceilings for an unattended desk. Tighter than the discretionary ceilings in
# desk-risk-limits section 0, because nobody is reading the ticket before it goes.
AUTONOMY_CEILINGS = {
    "max_risk_per_trade_pct": 1.0,
    "max_total_open_risk_pct": 4.0,
    "max_leverage": 10,
    "max_positions": 6,
    "daily_loss_stop_pct": 5.0,
    "max_sends_per_hour": 10,
    "max_sends_per_day": 60,
    "max_slippage_bps": 50,
    "ticket_max_age_minutes": 30,
}

REQUIRED_LIMITS = (
    "max_risk_per_trade_pct",
    "max_total_open_risk_pct",
    "max_leverage",
    "max_positions",
    "max_notional_per_trade_usd",
    "allowed_markets",
    "daily_loss_stop_pct",
    "max_sends_per_hour",
    "max_sends_per_day",
    "ticket_max_age_minutes",
    "max_slippage_bps",
)

REQUIRED_TICKET = (
    "id", "network", "account", "market", "side", "size", "entry", "tif",
    "reduce_only", "leverage", "notional_usd", "risk_usd", "equity_usd",
    "stressed_distance", "slippage_bps", "risk_pass_at", "expires_at",
    "limits_version", "origin",
)


class GateError(Exception):
    pass


def utcnow(override: str | None = None) -> dt.datetime:
    if override:
        return parse_time(override)
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def parse_time(value: str) -> dt.datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def iso(value: dt.datetime) -> str:
    return value.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_json(path: str):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise GateError(f"cannot read {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise GateError(f"{path}: invalid JSON at line {exc.lineno}: {exc.msg}") from exc


def canonical(data) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def state_path(desk_root: str, *parts: str) -> str:
    return os.path.join(desk_root, STATE_DIR, *parts)


def ensure_state_dir(desk_root: str) -> None:
    os.makedirs(state_path(desk_root), exist_ok=True)


def gate_key(desk_root: str) -> bytes:
    path = state_path(desk_root, GATE_KEY_FILE)
    if os.path.exists(path):
        with open(path, "rb") as handle:
            key = handle.read().strip()
        if len(key) < 32:
            raise GateError(f"{path}: gate key is too short; delete it and rerun to regenerate")
        return key
    ensure_state_dir(desk_root)
    key = secrets.token_hex(32).encode("ascii")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(key + b"\n")
    return key


def sign(desk_root: str, ticket_sha: str, expires_at: str) -> str:
    message = f"{ticket_sha}|{expires_at}".encode("ascii")
    return hmac.new(gate_key(desk_root), message, hashlib.sha256).hexdigest()


# --------------------------------------------------------------------------- policy

def load_policy(desk_root: str) -> dict:
    path = os.path.join(desk_root, POLICY_FILE)
    if not os.path.exists(path):
        raise GateError(f"{path} does not exist: the desk has no autonomy policy, so nothing is auto-approved")
    policy = load_json(path)
    problems = validate_policy(policy)
    if problems:
        raise GateError("; ".join(problems))
    return policy


def validate_policy(policy) -> list[str]:
    problems: list[str] = []
    if not isinstance(policy, dict):
        return [f"{POLICY_FILE}: must be a JSON object"]
    if policy.get("version") != 1:
        problems.append(f"{POLICY_FILE}: version must be 1")
    mode = policy.get("mode")
    if mode not in ("off", "testnet", "mainnet"):
        problems.append(f"{POLICY_FILE}: mode must be off, testnet or mainnet")
    account = policy.get("account")
    if mode != "off" and not (isinstance(account, str) and account.startswith("0x") and len(account) == 42):
        problems.append(f"{POLICY_FILE}: account must be the 0x main account address the API wallet acts for")
    if not isinstance(policy.get("originate"), bool):
        problems.append(f"{POLICY_FILE}: originate must be true or false")
    limits = policy.get("limits")
    if not isinstance(limits, dict):
        return problems + [f"{POLICY_FILE}: limits must be an object"]
    for key in REQUIRED_LIMITS:
        if key not in limits:
            problems.append(f"{POLICY_FILE}: limits.{key} is required")
    for key, ceiling in AUTONOMY_CEILINGS.items():
        value = limits.get(key)
        if value is None:
            continue
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
            problems.append(f"{POLICY_FILE}: limits.{key} must be a positive number")
        elif value > ceiling:
            problems.append(
                f"{POLICY_FILE}: limits.{key} = {value} exceeds the autonomy ceiling {ceiling}; "
                "the policy may only tighten the desk's ceilings"
            )
    notional = limits.get("max_notional_per_trade_usd")
    if notional is not None and (not isinstance(notional, (int, float)) or notional <= 0):
        problems.append(f"{POLICY_FILE}: limits.max_notional_per_trade_usd must be a positive number")
    problems.extend(f"{POLICY_FILE}: {msg}" for msg in validate_ladder(limits.get("risk_ladder")))
    markets = limits.get("allowed_markets")
    if markets is not None and (not isinstance(markets, list) or not markets or not all(isinstance(m, str) and m for m in markets)):
        problems.append(f"{POLICY_FILE}: limits.allowed_markets must be a non-empty list of coin names")
    return problems


# --------------------------------------------------------------------------- inputs

def load_ticket(path: str) -> dict:
    ticket = load_json(path)
    if not isinstance(ticket, dict):
        raise GateError(f"{path}: ticket must be a JSON object")
    missing = [key for key in REQUIRED_TICKET if key not in ticket]
    if missing:
        raise GateError(f"{path}: ticket is missing {', '.join(missing)}")
    if ticket.get("kind") not in (None, "entry", "close", "protect", "cancel"):
        raise GateError(f"{path}: kind must be entry, close, protect or cancel")
    if ticket_kind(ticket) == "cancel":
        if not ticket["reduce_only"] or not isinstance(ticket.get("oid"), int):
            raise GateError(f"{path}: a cancel ticket must be reduce_only with an integer oid")
    elif not ticket["reduce_only"] and ticket.get("stop") is None:
        raise GateError(f"{path}: an entry ticket must carry a stop")
    return ticket


def ticket_kind(ticket: dict) -> str:
    if ticket.get("kind") in ("entry", "close", "protect", "cancel"):
        return ticket["kind"]
    if ticket.get("reduce_only"):
        return "protect" if ticket.get("stop") is not None else "close"
    return "entry"


def fetch_info(network: str, payload: dict) -> object:
    url = INFO_URL[network]
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "hypergrok-policy-gate/2"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise GateError(f"live read {payload.get('type')} on {network} unavailable: {exc}") from exc


def live_state(network: str, account: str, state_file: str | None, orders_file: str | None):
    state = load_json(state_file) if state_file else fetch_info(network, {"type": "clearinghouseState", "user": account})
    orders = load_json(orders_file) if orders_file else fetch_info(network, {"type": "frontendOpenOrders", "user": account})
    if not isinstance(state, dict) or "marginSummary" not in state:
        raise GateError("clearinghouseState is not a usable account read; the book is unavailable, not empty")
    if not isinstance(orders, list):
        raise GateError("frontendOpenOrders is not a usable read; protection state is unavailable")
    return state, orders


def positions(state: dict) -> list[dict]:
    found = []
    for item in state.get("assetPositions") or []:
        pos = item.get("position") or {}
        try:
            szi = float(pos.get("szi", 0))
        except (TypeError, ValueError):
            continue
        if szi != 0:
            found.append(pos)
    return found


UNIVERSE_MAX_AGE_MS = 6 * 3_600_000


def universe_coins(desk_root: str, network: str) -> list[str]:
    """Coins the engine last selected, if the file is fresh and for this network; else nothing is allowed."""
    path = state_path(desk_root, "universe.json")
    if not os.path.exists(path):
        return []
    try:
        record = load_json(path)
    except GateError:
        return []
    if record.get("network") != network:
        return []
    written = int(record.get("written_at_ms") or 0)
    if int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000) - written > UNIVERSE_MAX_AGE_MS:
        return []
    return [str(c) for c in record.get("coins") or []]


def resting_stop(orders: list[dict], coin: str, szi: float) -> dict | None:
    close_side = "A" if szi > 0 else "B"
    for order in orders:
        if order.get("coin") != coin or not order.get("isTrigger") or not order.get("reduceOnly"):
            continue
        if order.get("side") != close_side:
            continue
        if order.get("orderType", "").lower().startswith("take"):
            continue
        try:
            size = float(order.get("sz", 0))
        except (TypeError, ValueError):
            continue
        if order.get("isPositionTpsl") or size >= abs(szi) - 1e-12:
            return order
    return None


def open_risk_usd(state: dict, orders: list[dict]) -> tuple[float, list[str]]:
    total, unprotected = 0.0, []
    for pos in positions(state):
        coin, szi = pos["coin"], float(pos["szi"])
        stop = resting_stop(orders, coin, szi)
        if stop is None:
            unprotected.append(coin)
            continue
        entry = float(pos.get("entryPx") or 0)
        trigger = float(stop.get("triggerPx") or 0)
        total += abs(entry - trigger) * abs(szi)
    return total, unprotected


# --------------------------------------------------------------------------- ledgers

def read_jsonl(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return rows


def append_jsonl(path: str, row: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")


def day_start_equity(desk_root: str, network: str, now: dt.datetime, equity_now: float) -> float:
    path = state_path(desk_root, f"day-{network}-{now:%Y%m%d}.json")
    if os.path.exists(path):
        return float(load_json(path)["start_equity_usd"])
    ensure_state_dir(desk_root)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"date": f"{now:%Y-%m-%d}", "network": network, "start_equity_usd": equity_now, "recorded_at": iso(now)}, handle)
    return equity_now


# --------------------------------------------------------------------------- the gate

def check(desk_root: str, ticket_path: str, now: dt.datetime, state_file: str | None, orders_file: str | None) -> dict:
    policy = load_policy(desk_root)
    ticket = load_ticket(ticket_path)
    limits = policy["limits"]
    gates: list[tuple[str, bool, str]] = []

    def gate(name: str, ok: bool, detail: str) -> None:
        gates.append((name, bool(ok), detail))

    reduce_only = bool(ticket["reduce_only"])
    kind = ticket_kind(ticket)
    mode = policy["mode"]
    gate("mode", mode != "off", f"autonomy mode is {mode}")
    gate("network", ticket["network"] == mode, f"ticket {ticket['network']} vs policy {mode}")
    gate("account", str(ticket["account"]).lower() == str(policy.get("account", "")).lower(), f"ticket account {ticket['account']}")

    halted = os.path.exists(state_path(desk_root, HALT_FILE))
    gate("halt", (not halted) or reduce_only, "desk halted; only reduce-only tickets pass" if halted else "not halted")

    expires = parse_time(ticket["expires_at"])
    passed_at = parse_time(ticket["risk_pass_at"])
    age_min = (now - passed_at).total_seconds() / 60
    gate("expiry", now < expires, f"expires {iso(expires)}, now {iso(now)}")
    gate("ticket-age", 0 <= age_min <= float(limits["ticket_max_age_minutes"]), f"{age_min:.1f} min since risk PASS (max {limits['ticket_max_age_minutes']})")

    market = str(ticket["market"])
    allowed = limits["allowed_markets"]
    if "*" in allowed:
        universe = universe_coins(desk_root, mode)
        gate("market", market in universe, f"{market} in the engine universe {universe}" if universe else f"policy allows '*' but autonomy/universe.json is missing or stale for {mode}")
    else:
        gate("market", market in allowed, f"{market} in {allowed}")
    gate("side", ticket["side"] in ("buy", "sell"), f"side {ticket['side']}")
    gate("tif", ticket["tif"] in ("Gtc", "Ioc", "Alo"), f"tif {ticket['tif']}")

    size, entry = float(ticket["size"]), float(ticket["entry"])
    notional = size * entry
    if kind == "cancel":
        gate("cancel-target", isinstance(ticket.get("oid"), int) and ticket["oid"] > 0, f"cancel oid {ticket.get('oid')}")
    else:
        gate("notional-matches", abs(notional - float(ticket["notional_usd"])) <= max(0.01 * notional, 0.5), f"size x entry = {notional:.2f}, ticket says {float(ticket['notional_usd']):.2f}")
        gate("min-notional", notional >= 10.0, f"notional {notional:.2f} USD")
        gate("max-notional", notional <= float(limits["max_notional_per_trade_usd"]), f"notional {notional:.2f} vs max {limits['max_notional_per_trade_usd']}")
        leverage = float(ticket["leverage"])
        gate("leverage", 0 < leverage <= float(limits["max_leverage"]) <= AUTONOMY_CEILINGS["max_leverage"], f"{leverage}x vs max {limits['max_leverage']}x")
        gate("slippage", float(ticket["slippage_bps"]) <= float(limits["max_slippage_bps"]), f"{ticket['slippage_bps']} bps vs max {limits['max_slippage_bps']}")

    equity_ticket = float(ticket["equity_usd"])
    risk_usd = float(ticket["risk_usd"])
    stressed = float(ticket["stressed_distance"])
    recomputed = size * stressed
    if not reduce_only:
        stop = float(ticket["stop"])
        stop_ok = (ticket["side"] == "buy" and stop < entry) or (ticket["side"] == "sell" and stop > entry)
        gate("stop-side", stop_ok, f"stop {stop} vs entry {entry} for a {ticket['side']}")
        gate("stress", stressed >= abs(entry - stop), f"stressed distance {stressed} vs nominal {abs(entry - stop):.4f}")
        gate("risk-arithmetic", abs(recomputed - risk_usd) <= max(0.02 * risk_usd, 0.05), f"size x stressed = {recomputed:.2f}, ticket risk {risk_usd:.2f}")

    state, orders = live_state(mode, policy["account"], state_file, orders_file)
    equity_live = float(state["marginSummary"]["accountValue"])
    gate("equity-fresh", equity_live > 0 and abs(equity_live - equity_ticket) <= 0.05 * equity_live, f"live equity {equity_live:.2f}, ticket {equity_ticket:.2f}")

    risk_pct = 100.0 * risk_usd / equity_live if equity_live else float("inf")
    peak = update_peak(desk_root, mode, equity_live, iso(now))
    scale, drawdown = ladder_scale(peak, equity_live, limits.get("risk_ladder"))
    if not reduce_only:
        budget = float(limits["max_risk_per_trade_pct"]) * scale
        gate("risk-per-trade", risk_pct <= budget + 1e-9 and float(limits["max_risk_per_trade_pct"]) <= AUTONOMY_CEILINGS["max_risk_per_trade_pct"],
             f"{risk_pct:.3f}% vs budget {budget:.3f}% (max {limits['max_risk_per_trade_pct']}% x ladder {scale} at {drawdown:.2f}% drawdown from peak {peak:.2f})")

    existing_risk, unprotected = open_risk_usd(state, orders)
    open_positions = positions(state)
    same_market = any(p["coin"] == market for p in open_positions)
    if not reduce_only:
        gate("protection", not unprotected, "unprotected: " + ", ".join(unprotected) if unprotected else "every open position has a resting stop")
        after = existing_risk + risk_usd
        after_pct = 100.0 * after / equity_live if equity_live else float("inf")
        gate("open-risk", after_pct <= float(limits["max_total_open_risk_pct"]) <= AUTONOMY_CEILINGS["max_total_open_risk_pct"], f"{after_pct:.3f}% after (existing {existing_risk:.2f} + {risk_usd:.2f}) vs max {limits['max_total_open_risk_pct']}%")
        count_after = len(open_positions) + (0 if same_market else 1)
        gate("positions", count_after <= int(limits["max_positions"]), f"{count_after} positions after vs max {limits['max_positions']}")
    elif kind == "cancel":
        resting = any(int(o.get("oid", -1)) == ticket["oid"] and o.get("coin") == market for o in orders if str(o.get("oid", "")).lstrip("-").isdigit())
        gate("cancel-resting", resting, f"oid {ticket['oid']} " + ("is resting on the exchange" if resting else "is not in frontendOpenOrders; nothing to cancel"))
    else:
        gate("reduce-only-target", same_market, f"reduce-only ticket on {market} " + ("with an open position" if same_market else "but no position is open"))

    start_equity = day_start_equity(desk_root, mode, now, equity_live)
    day_pnl_pct = 100.0 * (equity_live - start_equity) / start_equity if start_equity else 0.0
    loss_stop = float(limits["daily_loss_stop_pct"])
    if not reduce_only:
        gate("daily-loss", day_pnl_pct > -loss_stop, f"day PnL {day_pnl_pct:+.2f}% vs stop -{loss_stop}% (start {start_equity:.2f})")

    sends = read_jsonl(state_path(desk_root, SENDS_LEDGER))
    sent_ids = {row.get("id") for row in sends}
    gate("not-sent", ticket["id"] not in sent_ids, f"{ticket['id']} " + ("already in the send ledger" if ticket["id"] in sent_ids else "not yet sent"))
    hour_ago, day_ago = now - dt.timedelta(hours=1), now - dt.timedelta(hours=24)
    times = []
    for row in sends:
        try:
            times.append(parse_time(row["sent_at"]))
        except (KeyError, ValueError):
            continue
    per_hour = sum(1 for t in times if t > hour_ago)
    per_day = sum(1 for t in times if t > day_ago)
    gate("rate-hour", per_hour < int(limits["max_sends_per_hour"]), f"{per_hour} sends in the last hour vs max {limits['max_sends_per_hour']}")
    gate("rate-day", per_day < int(limits["max_sends_per_day"]), f"{per_day} sends in the last 24h vs max {limits['max_sends_per_day']}")

    cooldown = float(limits.get("cooldown_after_loss_minutes", 0) or 0)
    if cooldown and not reduce_only:
        events = read_jsonl(state_path(desk_root, EVENTS_LOG))
        last_loss = None
        for row in events:
            if row.get("type") == "realised_loss":
                try:
                    when = parse_time(row["at"])
                except (KeyError, ValueError):
                    continue
                last_loss = when if last_loss is None or when > last_loss else last_loss
        if last_loss is not None:
            since = (now - last_loss).total_seconds() / 60
            gate("cooldown", since >= cooldown, f"{since:.0f} min since last realised loss vs cooldown {cooldown:.0f}")

    if policy.get("originate") is False:
        gate("origin", str(ticket["origin"]).startswith("user"), f"origin {ticket['origin']}; policy only allows user-originated tickets")

    failed = [name for name, ok, _ in gates if not ok]
    verdict = "PASS" if not failed else "FAIL"
    result = {
        "verdict": verdict,
        "id": ticket["id"],
        "checked_at": iso(now),
        "failed": failed,
        "gates": [{"gate": name, "ok": ok, "detail": detail} for name, ok, detail in gates],
    }
    if verdict == "PASS":
        with open(ticket_path, "rb") as handle:
            ticket_sha = sha256_hex(handle.read())
        approval_expiry = min(expires, now + dt.timedelta(minutes=APPROVAL_TTL_MINUTES))
        approval = {
            "id": ticket["id"],
            "ticket_path": os.path.basename(ticket_path),
            "ticket_sha256": ticket_sha,
            "issued_at": iso(now),
            "expires_at": iso(approval_expiry),
            "policy_mode": mode,
            "gates_passed": [name for name, _, _ in gates],
            "token": sign(desk_root, ticket_sha, iso(approval_expiry)),
        }
        approval_path = approval_file_for(ticket_path)
        with open(approval_path, "w", encoding="utf-8") as handle:
            json.dump(approval, handle, indent=2, sort_keys=True)
        result["approval_path"] = approval_path
        append_jsonl(state_path(desk_root, EVENTS_LOG), {"type": "policy_pass", "id": ticket["id"], "at": iso(now)})
    else:
        append_jsonl(state_path(desk_root, EVENTS_LOG), {"type": "policy_fail", "id": ticket["id"], "at": iso(now), "failed": failed})
    return result


def approval_file_for(ticket_path: str) -> str:
    base = ticket_path[: -len(".ticket.json")] if ticket_path.endswith(".ticket.json") else os.path.splitext(ticket_path)[0]
    return base + ".approval.json"


def verify(desk_root: str, ticket_path: str, now: dt.datetime) -> dict:
    approval_path = approval_file_for(ticket_path)
    if not os.path.exists(approval_path):
        return {"valid": False, "reason": f"no approval file at {approval_path}; run policy_gate.py check first"}
    approval = load_json(approval_path)
    with open(ticket_path, "rb") as handle:
        ticket_sha = sha256_hex(handle.read())
    if approval.get("ticket_sha256") != ticket_sha:
        return {"valid": False, "reason": "ticket changed after the policy PASS; a new check is required"}
    expires_at = approval.get("expires_at", "")
    try:
        if now >= parse_time(expires_at):
            return {"valid": False, "reason": f"approval expired at {expires_at}"}
    except ValueError:
        return {"valid": False, "reason": "approval carries no usable expiry"}
    expected = sign(desk_root, ticket_sha, expires_at)
    if not hmac.compare_digest(expected, str(approval.get("token", ""))):
        return {"valid": False, "reason": "approval token does not verify against this desk's gate key"}
    ticket = load_json(ticket_path)
    sent_ids = {row.get("id") for row in read_jsonl(state_path(desk_root, SENDS_LEDGER))}
    if ticket.get("id") in sent_ids:
        return {"valid": False, "reason": f"{ticket.get('id')} is already in the send ledger; one approval, one send"}
    if os.path.exists(state_path(desk_root, HALT_FILE)) and not ticket.get("reduce_only"):
        return {"valid": False, "reason": "desk is halted; only reduce-only tickets may send"}
    return {"valid": True, "id": ticket.get("id"), "expires_at": expires_at, "ticket_sha256": ticket_sha}


# --------------------------------------------------------------------------- cli

def render(result: dict) -> str:
    lines = [f"POLICY GATE | {result['id']} | {result['verdict']} | {result['checked_at']}"]
    for row in result["gates"]:
        lines.append(f"  [{'ok' if row['ok'] else 'FAIL'}] {row['gate']}: {row['detail']}")
    if result["verdict"] == "PASS":
        lines.append(f"approval written: {result['approval_path']}")
    else:
        lines.append("failed gates: " + ", ".join(result["failed"]))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--desk-root", required=True)
        p.add_argument("--ticket", required=True)
        p.add_argument("--now", help="override the clock (UTC ISO-8601), for tests")
        p.add_argument("--json", action="store_true")
        if name == "check":
            p.add_argument("--state", help="clearinghouseState JSON file instead of a live read")
            p.add_argument("--orders", help="frontendOpenOrders JSON file instead of a live read")
    p = sub.add_parser("policy")
    p.add_argument("--desk-root", required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "policy":
            policy = load_policy(args.desk_root)
            print(f"ok: autonomy policy mode={policy['mode']} originate={policy['originate']} markets={policy['limits']['allowed_markets']}")
            return 0
        now = utcnow(args.now)
        if args.command == "check":
            result = check(args.desk_root, args.ticket, now, args.state, args.orders)
            print(json.dumps(result, indent=2) if args.json else render(result))
            return 0 if result["verdict"] == "PASS" else 1
        result = verify(args.desk_root, args.ticket, now)
        print(json.dumps(result, indent=2) if args.json else ("valid: " + result.get("id", "") if result["valid"] else "invalid: " + result["reason"]))
        return 0 if result["valid"] else 1
    except GateError as exc:
        print(f"policy gate: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
