#!/usr/bin/env python3
"""Send one policy-approved ticket to Hyperliquid, once, and reconcile it.

This is the only script on the desk that signs an `/exchange` action. It refuses
to run unless `policy_gate.py` has written a valid, unexpired, unspent approval
for the exact ticket bytes, and it records its intent in the send ledger before
the request leaves the machine so a lost response can be reconciled by cloid.

  desk_send.py --desk-root DIR --ticket proposals/HG-...ticket.json [--dry-run] [--timeout 15]

Environment: HYPERLIQUID_NETWORK, HYPERLIQUID_ACCOUNT_ADDRESS, and the API wallet
key in HYPERLIQUID_PRIVATE_KEY or ~/.hyperliquid/api-wallet.key (never printed).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import secrets
import sys
import time
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

try:
    import eth_account
    from hyperliquid.exchange import Exchange
    from hyperliquid.info import Info
    from hyperliquid.utils import constants
    from hyperliquid.utils.types import Cloid
except ImportError:
    eth_account = Exchange = Info = constants = Cloid = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import policy_gate  # noqa: E402
from engine import secrets as secrets_source  # noqa: E402

STOP_BOUND = 0.05
TP_BOUND = 0.01
EXPIRES_AFTER_MS = 60_000
MAKER_POLL_S = 3.0
DEFAULT_EXECUTION = {"style": "taker", "maker_offset_bps": 1.0, "maker_wait_s": 45}


def execution_plan(ticket: dict) -> dict:
    plan = {**DEFAULT_EXECUTION, **(ticket.get("execution") or {})}
    if plan["style"] not in ("taker", "maker-first"):
        plan["style"] = "taker"
    plan["maker_wait_s"] = max(1, min(int(plan["maker_wait_s"]), 300))
    return plan


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def load_key() -> str:
    try:
        return secrets_source.load_key()
    except secrets_source.KeyUnavailable as exc:
        raise SystemExit(f"desk_send: no usable API wallet key ({exc}); see desk-operations section on secrets") from exc


def round_px(sz_decimals: int, px: float) -> float:
    px = float(px)
    if px >= 100_000:
        return float(round(px))
    max_dec = max(6 - sz_decimals, 0)
    px = float(f"{px:.5g}")
    return float(Decimal(str(px)).quantize(Decimal(1).scaleb(-max_dec), rounding=ROUND_HALF_UP))


def round_sz(sz_decimals: int, sz: float) -> float:
    return float(Decimal(str(sz)).quantize(Decimal(1).scaleb(-sz_decimals), rounding=ROUND_DOWN))


def new_cloid() -> str:
    return "0x" + secrets.token_hex(16)


ticket_kind = policy_gate.ticket_kind


def build_orders(ticket: dict, sz_decimals: int, mid: float) -> tuple[list[dict], str]:
    """Turn ticket fields into SDK order requests. Returns (orders, grouping)."""
    coin = ticket["market"]
    is_buy = ticket["side"] == "buy"
    size = round_sz(sz_decimals, float(ticket["size"]))
    kind = ticket_kind(ticket)
    if kind == "cancel":
        return [{"coin": coin, "cancel_oid": int(ticket["oid"]), "cloid": new_cloid()}], "cancel"
    if size <= 0:
        raise SystemExit("desk_send: size rounds to zero at this market's szDecimals")

    if kind == "close":
        bound = float(ticket["slippage_bps"]) / 10_000
        px = round_px(sz_decimals, mid * (1 + bound) if is_buy else mid * (1 - bound))
        return [{"coin": coin, "is_buy": is_buy, "sz": size, "limit_px": px,
                 "order_type": {"limit": {"tif": "Ioc"}}, "reduce_only": True, "cloid": new_cloid()}], "na"

    if kind == "protect":
        trigger = round_px(sz_decimals, float(ticket["stop"]))
        worst = round_px(sz_decimals, trigger * (1 + STOP_BOUND) if is_buy else trigger * (1 - STOP_BOUND))
        return [{"coin": coin, "is_buy": is_buy, "sz": size, "limit_px": worst,
                 "order_type": {"trigger": {"triggerPx": trigger, "isMarket": True, "tpsl": "sl"}},
                 "reduce_only": True, "cloid": new_cloid()}], "na"

    plan = execution_plan(ticket)
    if plan["style"] == "maker-first":
        offset = float(plan["maker_offset_bps"]) / 10_000
        entry = round_px(sz_decimals, mid * (1 - offset) if is_buy else mid * (1 + offset))
        tif = "Alo"
    else:
        entry = round_px(sz_decimals, float(ticket["entry"]))
        tif = ticket.get("tif", "Gtc")
    orders = [{"coin": coin, "is_buy": is_buy, "sz": size, "limit_px": entry,
               "order_type": {"limit": {"tif": tif}}, "reduce_only": False, "cloid": new_cloid()}]
    stop = round_px(sz_decimals, float(ticket["stop"]))
    stop_worst = round_px(sz_decimals, stop * (1 - STOP_BOUND) if is_buy else stop * (1 + STOP_BOUND))
    if ticket.get("take_profit") is not None:
        tp = round_px(sz_decimals, float(ticket["take_profit"]))
        tp_worst = round_px(sz_decimals, tp * (1 - TP_BOUND) if is_buy else tp * (1 + TP_BOUND))
        orders.append({"coin": coin, "is_buy": not is_buy, "sz": size, "limit_px": tp_worst,
                       "order_type": {"trigger": {"triggerPx": tp, "isMarket": True, "tpsl": "tp"}},
                       "reduce_only": True, "cloid": new_cloid()})
    orders.append({"coin": coin, "is_buy": not is_buy, "sz": size, "limit_px": stop_worst,
                   "order_type": {"trigger": {"triggerPx": stop, "isMarket": True, "tpsl": "sl"}},
                   "reduce_only": True, "cloid": new_cloid()})
    return orders, "normalTpsl"


def price_still_valid(ticket: dict, mid: float) -> tuple[bool, str]:
    kind = ticket_kind(ticket)
    if kind == "close":
        return True, f"close at market, mid {mid}"
    if kind == "cancel":
        return True, f"cancel oid {ticket.get('oid')}, mid {mid}"
    reference = float(ticket["stop"]) if kind == "protect" else float(ticket["entry"])
    if kind == "protect":
        ok = (ticket["side"] == "sell" and reference < mid) or (ticket["side"] == "buy" and reference > mid)
        return ok, f"stop {reference} vs mid {mid} ({'correct' if ok else 'wrong'} side)"
    tolerance = float(ticket["slippage_bps"]) / 10_000
    drift = abs(mid - reference) / reference
    return drift <= tolerance, f"mid {mid} is {drift * 1e4:.1f} bps from entry {reference} (tolerance {tolerance * 1e4:.0f} bps)"


def sdk_orders(orders: list[dict]) -> list[dict]:
    converted = []
    for order in orders:
        item = dict(order)
        item["cloid"] = Cloid.from_str(order["cloid"])
        converted.append(item)
    return converted


def current_leverage(info, account: str, coin: str) -> tuple[int, str] | None:
    state = info.user_state(account)
    for item in state.get("assetPositions", []):
        pos = item.get("position") or {}
        if pos.get("coin") == coin and isinstance(pos.get("leverage"), dict):
            return int(pos["leverage"].get("value", 0)), str(pos["leverage"].get("type", "cross"))
    return None


def ensure_leverage(exchange, info, account: str, ticket: dict) -> dict | None:
    """Set the ticket's leverage before an entry when the account differs. Confirmed from clearinghouseState."""
    wanted = int(ticket["leverage"])
    is_cross = str(ticket.get("margin_mode", "cross")).lower() != "isolated"
    coin = ticket["market"]
    current = current_leverage(info, account, coin)
    if current == (wanted, "cross" if is_cross else "isolated"):
        return None
    response = exchange.update_leverage(wanted, coin, is_cross)
    return {"requested": {"leverage": wanted, "cross": is_cross}, "previous": current, "response": response,
            "confirmed": current_leverage(info, account, coin)}


def leverage_ok(step: dict, ticket: dict) -> bool:
    wanted = (int(ticket["leverage"]), str(ticket.get("margin_mode", "cross")).lower())
    if step.get("confirmed") == wanted:
        return True
    response = step.get("response")
    return step.get("confirmed") is None and isinstance(response, dict) and response.get("status") == "ok"


def record_fees(desk_root: str, info, account: str) -> None:
    """Write the account's live fee rates to autonomy/fees.json so sizing and the execution controller use real numbers."""
    try:
        fees = info.user_fees(account)
        taker = float(fees.get("userCrossRate") or 0.0)
        maker = float(fees.get("userAddRate") or 0.0)
    except Exception:  # noqa: BLE001 - a missing read leaves the previous file in place
        return
    if taker <= 0:
        return
    path = policy_gate.state_path(desk_root, "fees.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"taker": taker, "maker": maker, "at": policy_gate.iso(utcnow()), "source": "userFees"}, handle, indent=2)


def order_state(info, account: str, cloid: str) -> dict:
    """{'status': 'filled'|'open'|'canceled'|..., 'filled': float, 'orig': float, 'avg_px': float|None} from orderStatus by cloid."""
    try:
        payload = info.query_order_by_cloid(account, Cloid.from_str(cloid))
    except Exception as exc:  # noqa: BLE001
        return {"status": "unavailable", "filled": 0.0, "orig": 0.0, "avg_px": None, "error": str(exc)}
    order = (payload or {}).get("order") or {}
    inner = order.get("order") or {}
    orig = float(inner.get("origSz") or 0.0)
    remaining = float(inner.get("sz") or 0.0)
    status = str(order.get("status") or payload.get("status") or "unknown")
    filled = max(0.0, orig - remaining) if status != "filled" else orig
    return {"status": status, "filled": filled, "orig": orig, "avg_px": None, "raw": payload}


def maker_first(exchange, info, account: str, coin: str, ticket: dict, orders: list[dict], sz_decimals: int, plan: dict, log: list[dict]) -> tuple[object, list[str]]:
    """Post the entry Alo with its stop, wait, then cancel and fall back to a bounded IOC for whatever did not fill.

    Every step is one signed action under the same approval; each is appended to `log`
    with its response so the execution record shows exactly what happened. Returns
    (last response, all cloids used).
    """
    cloids = [o["cloid"] for o in orders]
    entry_order = orders[0]
    response = exchange.bulk_orders(sdk_orders(orders), grouping="normalTpsl")
    log.append({"step": "maker-post", "at": policy_gate.iso(utcnow()), "orders": orders, "response": response})
    statuses = (((response or {}).get("response") or {}).get("data") or {}).get("statuses") or []
    if statuses and isinstance(statuses[0], dict) and "error" in statuses[0]:
        log.append({"step": "maker-rejected", "at": policy_gate.iso(utcnow()), "error": statuses[0]["error"]})
        return taker_fallback(exchange, info, account, coin, ticket, entry_order, float(entry_order["sz"]), sz_decimals, plan, log, cloids)
    deadline = time.time() + plan["maker_wait_s"]
    state = order_state(info, account, entry_order["cloid"])
    while time.time() < deadline and state["status"] not in ("filled", "canceled", "rejected", "marginCanceled"):
        time.sleep(MAKER_POLL_S)
        state = order_state(info, account, entry_order["cloid"])
    log.append({"step": "maker-wait", "at": policy_gate.iso(utcnow()), "state": {k: v for k, v in state.items() if k != "raw"}})
    if state["status"] == "filled":
        return response, cloids
    exchange.set_expires_after(int(time.time() * 1000) + EXPIRES_AFTER_MS)
    cancel = exchange.cancel_by_cloid(coin, Cloid.from_str(entry_order["cloid"]))
    log.append({"step": "maker-cancel", "at": policy_gate.iso(utcnow()), "response": cancel})
    time.sleep(1.0)
    state = order_state(info, account, entry_order["cloid"])
    filled = float(state.get("filled") or 0.0)
    remaining = round_sz(sz_decimals, max(0.0, float(entry_order["sz"]) - filled))
    if filled > 0:
        stop_order = next(o for o in orders if o["order_type"].get("trigger", {}).get("tpsl") == "sl")
        protect = {**stop_order, "sz": round_sz(sz_decimals, filled), "cloid": new_cloid()}
        exchange.set_expires_after(int(time.time() * 1000) + EXPIRES_AFTER_MS)
        prot = exchange.bulk_orders(sdk_orders([protect]), grouping="na")
        cloids.append(protect["cloid"])
        log.append({"step": "protect-partial", "at": policy_gate.iso(utcnow()), "filled": filled, "order": protect, "response": prot})
    if remaining <= 0:
        return response, cloids
    return taker_fallback(exchange, info, account, coin, ticket, entry_order, remaining, sz_decimals, plan, log, cloids)


def taker_fallback(exchange, info, account: str, coin: str, ticket: dict, entry_order: dict, size: float, sz_decimals: int, plan: dict, log: list[dict], cloids: list[str]) -> tuple[object, list[str]]:
    mid = float(info.all_mids()[coin])
    reference = float(ticket["entry"])
    tolerance = float(ticket["slippage_bps"]) / 10_000
    if abs(mid - reference) / reference > tolerance:
        log.append({"step": "taker-skipped", "at": policy_gate.iso(utcnow()), "reason": f"mid {mid} moved {abs(mid - reference) / reference * 1e4:.1f} bps from the ticket entry {reference}; tolerance {tolerance * 1e4:.0f} bps"})
        return {"status": "ok", "response": {"type": "order", "data": {"statuses": ["taker fallback skipped: price moved"]}}}, cloids
    if size * mid < 10:
        log.append({"step": "taker-skipped", "at": policy_gate.iso(utcnow()), "reason": "remainder below the 10 USD minimum"})
        return {"status": "ok", "response": {"type": "order", "data": {"statuses": ["taker fallback skipped: remainder too small"]}}}, cloids
    is_buy = entry_order["is_buy"]
    px = round_px(sz_decimals, mid * (1 + tolerance) if is_buy else mid * (1 - tolerance))
    taker_ticket = {**ticket, "size": size, "entry": px, "tif": "Ioc", "execution": {"style": "taker"}}
    fallback_orders, _ = build_orders(taker_ticket, sz_decimals, mid)
    exchange.set_expires_after(int(time.time() * 1000) + EXPIRES_AFTER_MS)
    response = exchange.bulk_orders(sdk_orders(fallback_orders), grouping="normalTpsl")
    cloids.extend(o["cloid"] for o in fallback_orders)
    log.append({"step": "taker-fallback", "at": policy_gate.iso(utcnow()), "orders": fallback_orders, "response": response})
    return response, cloids


def reconcile(info, account: str, coin: str, cloids: list[str]) -> dict:
    out: dict = {"read_at": policy_gate.iso(utcnow()), "orders": {}, "fills": [], "position": None}
    for cloid in cloids:
        try:
            out["orders"][cloid] = info.query_order_by_cloid(account, Cloid.from_str(cloid))
        except Exception as exc:  # noqa: BLE001 - a failed read is recorded as unavailable
            out["orders"][cloid] = {"unavailable": str(exc)}
    try:
        fills = info.user_fills(account)
        out["fills"] = [f for f in fills if f.get("cloid") in cloids]
    except Exception as exc:  # noqa: BLE001
        out["fills"] = {"unavailable": str(exc)}
    try:
        state = info.user_state(account)
        for item in state.get("assetPositions", []):
            if item["position"]["coin"] == coin and float(item["position"]["szi"]) != 0:
                out["position"] = item["position"]
        out["account_value"] = state["marginSummary"]["accountValue"]
    except Exception as exc:  # noqa: BLE001
        out["position"] = {"unavailable": str(exc)}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desk-root", required=True)
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--dry-run", action="store_true", help="verify, build and print the action; sign nothing")
    parser.add_argument("--timeout", type=float, default=15.0)
    args = parser.parse_args(argv)

    now = utcnow()
    verdict = policy_gate.verify(args.desk_root, args.ticket, now)
    if not verdict["valid"]:
        print(f"desk_send: refused: {verdict['reason']}", file=sys.stderr)
        return 1
    ticket = policy_gate.load_json(args.ticket)
    network = os.environ.get("HYPERLIQUID_NETWORK", "testnet")
    account = os.environ.get("HYPERLIQUID_ACCOUNT_ADDRESS", "")
    if network != ticket["network"]:
        print(f"desk_send: refused: HYPERLIQUID_NETWORK={network} but the ticket is for {ticket['network']}", file=sys.stderr)
        return 1
    if account.lower() != str(ticket["account"]).lower():
        print("desk_send: refused: HYPERLIQUID_ACCOUNT_ADDRESS does not match the ticket account", file=sys.stderr)
        return 1
    if Info is None:
        print("desk_send: hyperliquid-python-sdk is not installed (hyperliquid-setup section 2)", file=sys.stderr)
        return 2

    base = constants.MAINNET_API_URL if network == "mainnet" else constants.TESTNET_API_URL
    info = Info(base, skip_ws=True)
    record_fees(args.desk_root, info, account)
    universe = {a["name"]: a for a in info.meta()["universe"]}
    coin = ticket["market"]
    if coin not in universe:
        print(f"desk_send: refused: {coin} is not in {network} meta.universe", file=sys.stderr)
        return 1
    sz_decimals = int(universe[coin]["szDecimals"])
    mid = float(info.all_mids()[coin])
    ok, detail = price_still_valid(ticket, mid)
    if not ok:
        print(f"desk_send: refused: price check failed: {detail}", file=sys.stderr)
        policy_gate.append_jsonl(policy_gate.state_path(args.desk_root, policy_gate.EVENTS_LOG),
                                 {"type": "send_refused", "id": ticket["id"], "at": policy_gate.iso(now), "reason": detail})
        return 1

    orders, grouping = build_orders(ticket, sz_decimals, mid)
    for order in orders:
        if "cancel_oid" in order:
            continue
        if order["sz"] * order["limit_px"] < 10 and not order["reduce_only"]:
            print("desk_send: refused: notional below the 10 USD minimum after rounding", file=sys.stderr)
            return 1
    cloids = [o["cloid"] for o in orders]
    expires_after_ms = int(time.time() * 1000) + EXPIRES_AFTER_MS
    intent = {
        "id": ticket["id"], "network": network, "account": account, "kind": ticket_kind(ticket),
        "grouping": grouping, "orders": orders, "cloids": cloids, "mid_at_send": mid, "price_check": detail,
        "expires_after_ms": expires_after_ms, "ticket_sha256": verdict["ticket_sha256"],
    }
    plan = execution_plan(ticket)
    print(f"SEND {ticket['id']} | {network} | {ticket_kind(ticket)} | grouping {grouping} | execution {plan['style']}")
    for order in orders:
        if "cancel_oid" in order:
            print(f"  cancel {order['coin']} oid {order['cancel_oid']}")
            continue
        print(f"  {order['coin']} {'buy' if order['is_buy'] else 'sell'} {order['sz']} @ {order['limit_px']} "
              f"{json.dumps(order['order_type'])} reduceOnly={order['reduce_only']} cloid={order['cloid']}")
    if ticket_kind(ticket) == "entry":
        print(f"  leverage: {ticket['leverage']}x {ticket.get('margin_mode', 'cross')} (set first if the account differs)")
    print(f"  price check: {detail}")
    if args.dry_run:
        print("dry run: nothing signed, nothing sent")
        return 0

    ledger = policy_gate.state_path(args.desk_root, policy_gate.SENDS_LEDGER)
    sent_at = policy_gate.iso(utcnow())
    policy_gate.append_jsonl(ledger, {**intent, "sent_at": sent_at, "status": "in-flight"})

    exchange = Exchange(eth_account.Account.from_key(load_key()), base, account_address=account, timeout=args.timeout)
    exchange.set_expires_after(expires_after_ms)
    response: object
    outcome = "unknown"
    leverage_step = None
    steps: list[dict] = []
    try:
        if ticket_kind(ticket) == "entry":
            leverage_step = ensure_leverage(exchange, info, account, ticket)
            if leverage_step and not leverage_ok(leverage_step, ticket):
                raise SystemExit(f"desk_send: leverage did not confirm, nothing sent: {json.dumps(leverage_step, default=str)}")
        if grouping == "cancel":
            response = exchange.cancel(coin, orders[0]["cancel_oid"])
        elif ticket_kind(ticket) == "entry" and plan["style"] == "maker-first":
            response, cloids = maker_first(exchange, info, account, coin, ticket, orders, sz_decimals, plan, steps)
        else:
            response = exchange.bulk_orders(sdk_orders(orders), grouping=grouping)
        outcome = "responded"
    except SystemExit:
        raise
    except Exception as exc:  # noqa: BLE001 - after the request left, any exception is an unknown result
        response = {"exception": repr(exc)}
    responded_at = policy_gate.iso(utcnow())
    print(f"response ({outcome}) {responded_at}: {json.dumps(response, default=str)}")

    time.sleep(2)
    recon = reconcile(info, account, coin, cloids)
    record = {**intent, "sent_at": sent_at, "responded_at": responded_at, "outcome": outcome,
              "leverage_step": leverage_step, "execution_plan": plan, "steps": steps, "cloids": cloids, "response": response, "reconciliation": recon}
    execution_path = policy_gate.approval_file_for(args.ticket).replace(".approval.json", ".execution.json")
    with open(execution_path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, default=str, sort_keys=True)
    policy_gate.append_jsonl(ledger, {"id": ticket["id"], "sent_at": sent_at, "status": outcome,
                                      "cloids": cloids, "expires_after_ms": expires_after_ms})
    policy_gate.append_jsonl(policy_gate.state_path(args.desk_root, policy_gate.EVENTS_LOG),
                             {"type": "send", "id": ticket["id"], "at": sent_at, "outcome": outcome})
    print(f"execution record: {execution_path}")
    if outcome == "unknown":
        print("UNKNOWN RESULT: do not resend; reconcile by cloid until expiresAfter has passed (desk-incident-response A)")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
