#!/usr/bin/env python3
"""The systematic strategy engine: a deterministic loop that scans the liquid universe,
scores it, keeps every position protected, and hands tickets to the policy gate and
the sender. Stdlib only; signing happens in desk_send.py.

  strategy_engine.py --desk-root DIR --once            one tick
  strategy_engine.py --desk-root DIR --loop            tick every --interval seconds (default 60)
  strategy_engine.py --desk-root DIR --once --dry-run  compute and print tickets; no gate, no send
  strategy_engine.py --desk-root DIR --once --observe  gate but never send

Every tick: policy and halt state, strategy status (draft | paper | live), universe
refresh, live book, protection for any naked position, and on the decision clock
the exits and entries the scores call for. Anything unavailable is logged as such
and, after three consecutive failures, halts the desk. The engine never edits the
policy, never resumes a halt, and never sends outside desk_send.py.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import policy_gate  # noqa: E402
from engine import alerts, data, portfolio, risk, signals, strategies, universe  # noqa: E402

STRATEGY_DIR = os.path.join("strategies", portfolio.STRATEGY_NAME)
STATE_FILE = "engine-state.json"
HEARTBEAT_FILE = "engine-heartbeat.json"
LOG_FILE = "engine.log"
UNIVERSE_REFRESH_S = 15 * 60
CANDLE_REFRESH_S = 5 * 60
FUNDING_REFRESH_S = 60 * 60
LOOKBACK_HOURS = 400
MAX_FAILURES = 3
SEND_TIMEOUT_S = 60


def now_dt() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def log(desk_root: str, message: str) -> None:
    line = f"{policy_gate.iso(now_dt())} {message}"
    print(line)
    path = policy_gate.state_path(desk_root, LOG_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def load_state(desk_root: str) -> dict:
    path = policy_gate.state_path(desk_root, STATE_FILE)
    if os.path.exists(path):
        try:
            return policy_gate.load_json(path)
        except policy_gate.GateError:
            pass
    return {"held": {}, "last_universe_s": 0, "last_candles_s": 0, "last_funding_s": 0, "last_decision_hour": None, "failures": 0, "sequence": {}, "funding": {}}


def save_state(desk_root: str, state: dict) -> None:
    path = policy_gate.state_path(desk_root, STATE_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=1, sort_keys=True)


def heartbeat(desk_root: str, record: dict) -> None:
    path = policy_gate.state_path(desk_root, HEARTBEAT_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2, sort_keys=True)


def next_ticket_id(state: dict, now: dt.datetime) -> str:
    day = f"{now:%Y%m%d}"
    seq = int(state["sequence"].get(day, 0)) + 1
    state["sequence"] = {day: seq}
    return portfolio.ticket_id(now, seq)


def write_proposal(desk_root: str, ticket: dict, now: dt.datetime, evidence: str) -> str:
    proposals = os.path.join(desk_root, "proposals")
    os.makedirs(proposals, exist_ok=True)
    json_path = os.path.join(proposals, f"{ticket['id']}.ticket.json")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(ticket, handle, indent=2, sort_keys=True)
    md_path = os.path.join(proposals, f"{ticket['id']}.md")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(f"# {ticket['id']}\n\n- opened: {policy_gate.iso(now)} by engine ({ticket['origin']})\n- market: {ticket['market']}-PERP  network: {ticket['network']}  account: {ticket['account']}\n"
                     f"- kind: {ticket.get('kind')}  side: {ticket['side']}  size: {ticket['size']}\n- status: gate\n\n## evidence\n{evidence}\n\n## risk\nengine sizing: {json.dumps(ticket.get('engine', {}))}\n"
                     f"ticket: {os.path.basename(json_path)}\n\n## approval\n\n## execution\n\n## reconciliation\n\n## review\n")
    return json_path


def append_section(desk_root: str, ticket_id: str, section: str, text: str) -> None:
    path = os.path.join(desk_root, "proposals", f"{ticket_id}.md")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as handle:
        body = handle.read()
    marker = f"## {section}\n"
    if marker in body:
        body = body.replace(marker, marker + text.rstrip() + "\n", 1)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(body)


def gate_and_send(desk_root: str, ticket_path: str, ticket: dict, mode: str, dry: bool, observe: bool) -> str:
    """Returns sent | refused | failed | dry | unknown."""
    if dry:
        log(desk_root, f"dry run: would gate {ticket['id']} {ticket.get('kind')} {ticket['market']} {ticket['side']} {ticket['size']} @ {ticket['entry']}")
        return "dry"
    try:
        result = policy_gate.check(desk_root, ticket_path, now_dt(), None, None)
    except policy_gate.GateError as exc:
        log(desk_root, f"{ticket['id']} gate unavailable: {exc}")
        append_section(desk_root, ticket["id"], "approval", f"gate unavailable: {exc}")
        return "failed"
    append_section(desk_root, ticket["id"], "approval", policy_gate.render(result))
    if result["verdict"] != "PASS":
        log(desk_root, f"{ticket['id']} gate FAIL: {', '.join(result['failed'])}")
        return "failed"
    if observe:
        log(desk_root, f"{ticket['id']} gate PASS (observe mode: not sent)")
        return "dry"
    argv = [sys.executable, os.path.join(ROOT, "scripts", "desk_send.py"), "--desk-root", desk_root, "--ticket", ticket_path]
    env = {**os.environ, "HYPERLIQUID_NETWORK": mode}
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=SEND_TIMEOUT_S, check=False, env=env)
    except subprocess.TimeoutExpired:
        log(desk_root, f"{ticket['id']} sender timed out: treating as unknown result")
        return "unknown"
    append_section(desk_root, ticket["id"], "execution", (proc.stdout + proc.stderr).strip())
    if proc.returncode == 0:
        log(desk_root, f"{ticket['id']} sent")
        return "sent"
    if proc.returncode == 3:
        log(desk_root, f"{ticket['id']} UNKNOWN RESULT")
        alerts.send(desk_root, "unknown-send", f"{ticket['id']} {ticket['market']} {ticket['side']} {ticket['size']}")
        return "unknown"
    if proc.returncode == 0:
        pass
    log(desk_root, f"{ticket['id']} sender refused ({proc.returncode}): {proc.stderr.strip()[-300:]}")
    return "refused"


def halt(desk_root: str, reason: str) -> None:
    subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "kill_switch.py"), "halt", "--desk-root", desk_root, "--reason", reason, "--by", "engine"], check=False)
    log(desk_root, f"HALTED: {reason}")
    alerts.send(desk_root, "halt", reason)


def tick(desk_root: str, dry: bool, observe: bool) -> int:
    now = now_dt()
    now_s = int(now.timestamp())
    state = load_state(desk_root)
    try:
        policy = policy_gate.load_policy(desk_root)
    except policy_gate.GateError as exc:
        log(desk_root, f"policy invalid: {exc}")
        heartbeat(desk_root, {"at": policy_gate.iso(now), "status": "policy-invalid", "detail": str(exc)})
        return 2
    mode = policy["mode"]
    if mode == "off":
        heartbeat(desk_root, {"at": policy_gate.iso(now), "status": "off"})
        log(desk_root, "autonomy mode is off; nothing to do")
        return 0
    halted = os.path.exists(policy_gate.state_path(desk_root, policy_gate.HALT_FILE))
    try:
        key = policy_gate.gate_key(desk_root)
    except policy_gate.GateError as exc:
        log(desk_root, f"gate key unavailable: {exc}")
        key = None
    runnable, skipped = strategies.discover(desk_root, key, mode, now)
    for item in skipped:
        if item["reason"] != state.get("skip_reasons", {}).get(item["name"]):
            log(desk_root, f"strategy {item['name']} not run: {item['reason']}")
    state["skip_reasons"] = {item["name"]: item["reason"] for item in skipped}
    if not runnable:
        log(desk_root, "no runnable strategy (none is paper/live with an eligible, fresh, signed review); the engine only observes")
    trading = bool(runnable) and not dry
    limits = policy["limits"]
    account = policy["account"]
    params = runnable[0]["params"] if runnable else dict(signals.DEFAULT_PARAMS)
    slots = strategies.allocate_slots(runnable, int(limits["max_positions"]))
    status = ",".join(f"{r['name']}:{r['status']}" for r in runnable) or "none"

    try:
        if now_s - int(state.get("last_universe_s", 0)) >= UNIVERSE_REFRESH_S or universe.read_universe(desk_root) is None:
            rows = data.meta_and_ctxs(mode)
            ranking_rows = rows if mode == "mainnet" else data.meta_and_ctxs("mainnet")
            floors = policy.get("universe") or {}
            listed = {r["coin"] for r in rows if not r["delisted"]}
            ranked = [r for r in universe.rank_universe(ranking_rows, floors) if r["coin"] in listed]
            allowed = limits["allowed_markets"]
            if "*" not in allowed:
                ranked = [r for r in ranked if r["coin"] in allowed]
            universe.write_universe(desk_root, ranked, mode)
            data.record_oi(os.path.join(desk_root, "data"), mode, ranking_rows, now_s * 1000)
            state["last_universe_s"] = now_s
            state["sz_decimals"] = {r["coin"]: r["szDecimals"] for r in rows}
            state["funding_now"] = {r["coin"]: r["funding"] for r in rows}
            log(desk_root, f"universe ({'ranked on mainnet liquidity' if mode != 'mainnet' else 'mainnet'}): {', '.join(r['coin'] for r in ranked)}")
        uni = universe.read_universe(desk_root) or {"coins": []}
        coins = list(uni["coins"])
        if "BTC" not in coins:
            coins.append("BTC")
        live = data.clearinghouse_state(mode, account)
        orders = data.frontend_open_orders(mode, account)
        mids = data.all_mids(mode)
        state["failures"] = 0
    except data.DataError as exc:
        state["failures"] = int(state.get("failures", 0)) + 1
        log(desk_root, f"unavailable ({state['failures']}/{MAX_FAILURES}): {exc}")
        save_state(desk_root, state)
        heartbeat(desk_root, {"at": policy_gate.iso(now), "status": "unavailable", "detail": str(exc), "failures": state["failures"]})
        alerts.send(desk_root, "unavailable", f"{state['failures']}/{MAX_FAILURES}: {exc}")
        if state["failures"] >= MAX_FAILURES and not halted and trading:
            halt(desk_root, f"exchange reads unavailable {MAX_FAILURES} ticks running: {exc}")
        return 1

    equity = float(live["marginSummary"]["accountValue"])
    peak = risk.update_peak(desk_root, mode, equity, policy_gate.iso(now))
    ladder_scale, drawdown_pct = risk.ladder_scale(peak, equity, limits.get("risk_ladder"))
    fees = policy_gate.load_json(policy_gate.state_path(desk_root, "fees.json")) if os.path.exists(policy_gate.state_path(desk_root, "fees.json")) else {}
    taker_fee = float(fees.get("taker") or portfolio.TAKER_FEE_DEFAULT)
    exec_stats = policy_gate.load_json(policy_gate.state_path(desk_root, "execution-stats.json")) if os.path.exists(policy_gate.state_path(desk_root, "execution-stats.json")) else {}
    overrides = (exec_stats.get("recommended") or {}) if isinstance(exec_stats, dict) else {}
    oi_by_coin = data.load_oi(os.path.join(desk_root, "data"), mode)
    positions = {p["coin"]: p for p in policy_gate.positions(live)}
    held = state.get("held", {})
    for coin, pos in positions.items():
        szi = float(pos["szi"])
        if coin not in held:
            held[coin] = {"side": "long" if szi > 0 else "short", "opened_at_ms": now_s * 1000, "adopted": True}
        held[coin]["szi"] = szi
        held[coin]["upnl"] = float(pos.get("unrealizedPnl") or 0.0)
    for coin in list(held):
        if coin not in positions:
            pnl = float(held[coin].get("upnl") or 0.0)
            policy_gate.append_jsonl(policy_gate.state_path(desk_root, policy_gate.EVENTS_LOG),
                                     {"type": "realised_loss" if pnl < 0 else "realised_gain", "id": held[coin].get("ticket_id", ""), "at": policy_gate.iso(now), "pnl_usd": round(pnl, 2), "by": "engine", "coin": coin,
                                      "strategy": held[coin].get("strategy", ""), "network": mode, "hold_hours": round((now_s * 1000 - int(held[coin].get("opened_at_ms") or now_s * 1000)) / 3_600_000, 2),
                                      "exit": held[coin].get("exit", "stop-or-external"), "adopted": bool(held[coin].get("adopted"))})
            log(desk_root, f"{coin} position closed (last unrealised {pnl:+.2f})")
            del held[coin]
    state["held"] = held

    sent = refused = failed = 0
    outcomes: list[str] = []

    def issue(ticket: dict, evidence: str) -> str:
        nonlocal sent, refused, failed
        path = write_proposal(desk_root, ticket, now, evidence)
        outcome = gate_and_send(desk_root, path, ticket, mode, dry or not trading, observe)
        outcomes.append(outcome)
        if outcome == "sent":
            sent += 1
        elif outcome == "refused":
            refused += 1
        elif outcome == "failed":
            failed += 1
        return outcome

    unprotected = [c for c, p in positions.items() if policy_gate.resting_stop(orders, c, float(p["szi"])) is None]
    cache = data.CandleCache(os.path.join(desk_root, "data"), mode)
    bars_by_coin: dict[str, list[dict]] = {}
    need_candles = now_s - int(state.get("last_candles_s", 0)) >= CANDLE_REFRESH_S
    for coin in sorted(set(coins) | set(positions)):
        try:
            bars_by_coin[coin] = cache.refresh(coin, LOOKBACK_HOURS, now_s * 1000) if need_candles else cache.load(coin)
        except data.DataError as exc:
            log(desk_root, f"{coin} candles unavailable: {exc}")
    if need_candles:
        state["last_candles_s"] = now_s
    closed = {coin: bars[:-1] for coin, bars in bars_by_coin.items() if len(bars) > 1}

    for coin in unprotected:
        pos = positions[coin]
        series = signals.precompute_series(closed.get(coin, []), params) if closed.get(coin) else None
        atr_value = series["atr"][-1] if series and series["atr"] else abs(float(pos["entryPx"])) * 0.02
        if atr_value <= 0:
            atr_value = abs(float(pos["entryPx"])) * 0.02
        mid = mids.get(coin) or float(pos["entryPx"])
        ticket = portfolio.protect_ticket(next_ticket_id(state, now), mode, account, coin, float(pos["szi"]), float(pos["entryPx"]), atr_value, mid, equity, policy, params, now)
        outcome = issue(ticket, f"position {pos['szi']} {coin} without a resting reduce-only stop; ATR {atr_value:.6g} ({'from candles' if series else '2% fallback'})")
        if outcome == "unknown":
            halt(desk_root, f"unknown result on protect ticket {ticket['id']}")
            save_state(desk_root, state)
            return 3

    if now_s - int(state.get("last_funding_s", 0)) >= FUNDING_REFRESH_S:
        funding: dict[str, list[float]] = {}
        for coin in coins:
            try:
                lookback = max([int(r["params"]["carry_lookback_hours"]) for r in runnable] or [int(params["carry_lookback_hours"])])
                rows = data.funding_history(mode, coin, now_s * 1000 - lookback * data.HOUR_MS, now_s * 1000)
                funding[coin] = [r["rate"] for r in rows]
            except data.DataError as exc:
                log(desk_root, f"{coin} funding unavailable: {exc}")
        state["funding"] = funding
        state["last_funding_s"] = now_s
    funding_by_coin = state.get("funding", {})

    summary = {"universe": len(coins), "positions": len(positions), "unprotected": unprotected, "equity": equity, "peak_equity": peak,
               "ladder_scale": ladder_scale, "drawdown_pct": round(drawdown_pct, 3), "taker_fee": taker_fee,
               "strategies": {r["name"]: {"status": r["status"], "slots": slots.get(r["name"], 0)} for r in runnable}, "skipped": state["skip_reasons"], "plans": {}}
    decisions = state.get("last_decision", {})
    open_total = len(positions)
    for strat in runnable if closed else []:
        sp = strat["params"]
        name = strat["name"]
        decision_hour = now.hour - now.hour % max(1, int(sp["decision_interval_hours"]))
        decision_key = f"{now:%Y%m%d}-{decision_hour:02d}"
        if decisions.get(name) == decision_key:
            continue
        strat_coins = [c for c in coins if strat["allowed_markets"] is None or c in strat["allowed_markets"]]
        scored = signals.score_universe({c: b for c, b in closed.items() if c in strat_coins}, funding_by_coin, sp, oi_by_coin)
        reg = signals.regime(closed["BTC"], sp) if "BTC" in closed else {"gross_scale": 1.0, "long_bias": 0.0, "vol_pct": 0.5, "trend": 0.0}
        mine = {c: h for c, h in held.items() if c in positions and h.get("strategy", runnable[0]["name"]) == name}
        held_meta = {c: {"side": h["side"], "opened_at_ms": h.get("opened_at_ms")} for c, h in mine.items()}
        plan = portfolio.select_targets(scored, reg, held_meta, sp, int(slots.get(name, 0)))
        others = {c for c in positions if c not in mine}
        deferred = False
        plan["enter"] = {c: side for c, side in plan["enter"].items() if c not in others}
        top = sorted(((c, round(v["score"], 2)) for c, v in scored.items()), key=lambda x: -abs(x[1]))[:6]
        log(desk_root, f"decision {name} {decision_key}: regime trend {reg['trend']:+.3f} vol_pct {reg['vol_pct']:.2f} gross {reg['gross_scale']} | top {top} | exit {list(plan['exit'])} enter {plan['enter']}")
        summary["plans"][name] = {"regime": reg, "top": top, "plan": plan}
        for coin, reason in plan["exit"].items():
            pos = positions[coin]
            ticket = portfolio.close_ticket(next_ticket_id(state, now), mode, account, coin, float(pos["szi"]), mids.get(coin, float(pos["entryPx"])), equity, policy, now, reason)
            ticket["origin"] = f"strategist:{name}"
            held.setdefault(coin, {})["exit"] = "max hold" if "held longer" in reason else "signal"
            if issue(ticket, f"exit: {reason}; score {scored.get(coin, {}).get('score', float('nan')):+.3f}") == "unknown":
                halt(desk_root, f"unknown result on close ticket {ticket['id']}")
                save_state(desk_root, state)
                return 3
            open_total -= 1
        if halted:
            log(desk_root, f"{name}: halted, entries skipped; exits and protection still run")
        elif unprotected:
            log(desk_root, f"{name}: entries skipped this tick, a position was unprotected")
        else:
            for coin, side in plan["enter"].items():
                if open_total >= int(limits["max_positions"]):
                    log(desk_root, f"{name}: position budget full; {coin} skipped")
                    break
                info = scored[coin]
                mid = mids.get(coin)
                if mid is None:
                    continue
                sz_dec = int((state.get("sz_decimals") or {}).get(coin, 2))
                ticket = portfolio.entry_ticket(next_ticket_id(state, now), mode, account, coin, side, mid, info, equity, policy, sp, sz_dec, now,
                                                reg["gross_scale"] * ladder_scale, taker_fee=taker_fee, execution_override=overrides.get(coin))
                ticket["origin"] = f"strategist:{name}"
                if ticket["size"] <= 0 or ticket["notional_usd"] < 10:
                    log(desk_root, f"{name}: {coin} {side} size rounds below the minimum; skipped")
                    continue
                needed = float(limits.get("min_depth_multiple") or 0) * float(ticket["notional_usd"])
                if needed > 0:
                    try:
                        depth = data.l2_depth(mode, coin, 10.0)
                    except data.DataError as exc:
                        log(desk_root, f"{name}: {coin} book unavailable ({exc}); entry deferred")
                        deferred = True
                        continue
                    available = depth["ask_usd"] if side == "long" else depth["bid_usd"]
                    if available < needed:
                        log(desk_root, f"{name}: {coin} {side} deferred, thin book: {available:,.0f} USD within 10 bps vs {needed:,.0f} needed")
                        deferred = True
                        continue
                    ticket["engine"]["depth_usd_10bps"] = round(available, 2)
                evidence = (f"strategy {name}; score {info['score']:+.3f} (mom {info['z_momentum']:+.2f}, carry {info['z_carry']:+.2f}, mr {info['z_reversion']:+.2f}); "
                            f"mid {mid} allMids {policy_gate.iso(now)}; atr {info['atr']:.6g}; vol {info['vol']:.3f}; regime {reg}")
                outcome = issue(ticket, evidence)
                if outcome == "sent":
                    held[coin] = {"side": side, "opened_at_ms": now_s * 1000, "ticket_id": ticket["id"], "stop": ticket["stop"], "strategy": name}
                    open_total += 1
                elif outcome == "unknown":
                    halt(desk_root, f"unknown result on entry ticket {ticket['id']}")
                    save_state(desk_root, state)
                    return 3
        if deferred and now_s - int(state.get("deferred_since", {}).get(name, now_s)) < int(limits.get("entry_retry_minutes") or 30) * 60:
            state.setdefault("deferred_since", {}).setdefault(name, now_s)
            log(desk_root, f"{name}: decision {decision_key} left open for a thin-book retry")
        else:
            decisions[name] = decision_key
            state.get("deferred_since", {}).pop(name, None)
    state["last_decision"] = decisions

    state["held"] = held
    save_state(desk_root, state)
    record = {"at": policy_gate.iso(now), "status": "halted" if halted else ("trading" if trading else "observing"), "strategy_status": status, "mode": mode,
              "sent": sent, "refused": refused, "gate_failed": failed, **summary}
    heartbeat(desk_root, record)
    alerts.write_metrics(desk_root, record)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--desk-root", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--once", action="store_true")
    group.add_argument("--loop", action="store_true")
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--dry-run", action="store_true", help="compute and print tickets; no gate, no send")
    parser.add_argument("--observe", action="store_true", help="gate every ticket but never send")
    args = parser.parse_args(argv)
    desk_root = os.path.abspath(args.desk_root)
    if args.once:
        return tick(desk_root, args.dry_run, args.observe)
    log(desk_root, f"engine loop every {args.interval}s; halt with kill_switch.py, stop with Ctrl-C")
    while True:
        try:
            tick(desk_root, args.dry_run, args.observe)
        except Exception as exc:  # noqa: BLE001 - the loop survives a bad tick and records it
            log(desk_root, f"tick raised {exc!r}")
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
