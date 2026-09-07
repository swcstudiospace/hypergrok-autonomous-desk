#!/usr/bin/env python3
"""Offline tests for the strategy engine: signals, universe, portfolio, backtest and one dry tick. No network."""

from __future__ import annotations

import datetime
import json
import math
import os
import random
import shutil
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import strategy_engine  # noqa: E402
import paper_record  # noqa: E402
import strategy_review  # noqa: E402
import policy_gate  # noqa: E402
from engine import alerts, backtest, data, portfolio, signals, strategies, universe  # noqa: E402
from test_policy_gate import ACCOUNT, POLICY  # noqa: E402

HOUR = 3_600_000


def synthetic_bars(n: int, seed: int, drift: float = 0.0, vol: float = 0.01, start: float = 100.0, t0: int | None = None) -> list[dict]:
    if t0 is None:
        t0 = (int(time.time() * 1000) // (4 * HOUR)) * 4 * HOUR - n * HOUR
    rng = random.Random(seed)
    bars, px = [], start
    for i in range(n):
        o = px
        c = o * math.exp(drift + rng.gauss(0, vol))
        h, l = max(o, c) * (1 + abs(rng.gauss(0, vol / 3))), min(o, c) * (1 - abs(rng.gauss(0, vol / 3)))
        bars.append({"t": t0 + i * HOUR, "o": o, "h": h, "l": l, "c": c, "v": 1000.0})
        px = c
    return bars


class SignalCase(unittest.TestCase):
    def test_series_have_no_lookahead(self):
        bars = synthetic_bars(400, 1)
        full = signals.precompute_series(bars)
        partial = signals.precompute_series(bars[:300])
        for key in ("atr", "vol", "ema"):
            self.assertEqual(full[key][:300], partial[key])

    def test_momentum_ranks_trending_coin_first(self):
        bars = {"UP": synthetic_bars(400, 2, drift=0.004), "FLAT": synthetic_bars(400, 3), "DOWN": synthetic_bars(400, 4, drift=-0.004)}
        scored = signals.score_universe(bars, {}, {**signals.DEFAULT_PARAMS, "weights": {"momentum": 1.0, "carry": 0.0, "reversion": 0.0}})
        self.assertGreater(scored["UP"]["score"], scored["FLAT"]["score"])
        self.assertGreater(scored["FLAT"]["score"], scored["DOWN"]["score"])

    def test_carry_prefers_paid_side(self):
        self.assertGreater(signals.carry([-0.0001] * 24), 0)
        self.assertLess(signals.carry([0.0001] * 24), 0)
        self.assertEqual(signals.carry([]), 0.0)

    def test_zscores_are_clipped_and_centred(self):
        z = signals.zscores({"a": 1.0, "b": 2.0, "c": 3.0, "d": 100.0})
        self.assertLessEqual(max(z.values()), 3.0)
        self.assertLess(z["a"], z["b"])

    def test_regime_scales_gross_in_high_vol(self):
        calm = synthetic_bars(600, 5, vol=0.005, t0=1_700_000_000_000) + synthetic_bars(100, 6, vol=0.05, start=100.0, t0=1_700_000_000_000 + 600 * HOUR)
        reg = signals.regime(calm)
        self.assertEqual(reg["gross_scale"], 0.5)
        self.assertGreaterEqual(reg["vol_pct"], 0.85)


class UniverseCase(unittest.TestCase):
    def test_rank_applies_floors_and_order(self):
        rows = [
            {"coin": "BTC", "szDecimals": 5, "maxLeverage": 40, "delisted": False, "markPx": 100000.0, "midPx": 100000.0, "oraclePx": 1, "funding": 0, "openInterest": 30000.0, "dayNtlVlm": 9e8, "prevDayPx": 1},
            {"coin": "ETH", "szDecimals": 4, "maxLeverage": 25, "delisted": False, "markPx": 3000.0, "midPx": 3000.0, "oraclePx": 1, "funding": 0, "openInterest": 500000.0, "dayNtlVlm": 7e8, "prevDayPx": 1},
            {"coin": "TINY", "szDecimals": 0, "maxLeverage": 10, "delisted": False, "markPx": 1.0, "midPx": 1.0, "oraclePx": 1, "funding": 0, "openInterest": 1000.0, "dayNtlVlm": 1e5, "prevDayPx": 1},
            {"coin": "NEWLOWLEV", "szDecimals": 0, "maxLeverage": 3, "delisted": False, "markPx": 1.0, "midPx": 1.0, "oraclePx": 1, "funding": 0, "openInterest": 1e9, "dayNtlVlm": 1e9, "prevDayPx": 1},
            {"coin": "GONE", "szDecimals": 0, "maxLeverage": 10, "delisted": True, "markPx": 1.0, "midPx": 1.0, "oraclePx": 1, "funding": 0, "openInterest": 1e9, "dayNtlVlm": 1e9, "prevDayPx": 1},
        ]
        ranked = universe.rank_universe(rows)
        self.assertEqual([r["coin"] for r in ranked], ["BTC", "ETH"])
        ranked = universe.rank_universe(rows, {"max_universe": 1})
        self.assertEqual([r["coin"] for r in ranked], ["BTC"])


class PortfolioCase(unittest.TestCase):
    def test_sizing_respects_risk_and_caps(self):
        limits = POLICY["limits"]
        sized = portfolio.size_position(10_000.0, 0.5, 3000.0, 60.0, 0.6, signals.DEFAULT_PARAMS, limits, 4)
        self.assertLessEqual(sized["risk_usd"], 50.0 + 0.01)
        self.assertLessEqual(sized["notional_usd"], limits["max_notional_per_trade_usd"])
        self.assertGreater(sized["size"], 0)
        big = portfolio.size_position(10_000.0, 0.5, 3000.0, 3.0, 0.1, signals.DEFAULT_PARAMS, limits, 4)
        self.assertLessEqual(big["notional_usd"], 2000.0)
        self.assertIn(big["binding_cap"], ("vol", "notional", "margin"))

    def test_select_targets_thresholds_and_slots(self):
        scored = {c: {"score": s} for c, s in {"A": 1.5, "B": -1.4, "C": 1.1, "D": 0.2, "E": -0.9, "F": 1.05}.items()}
        params = {**signals.DEFAULT_PARAMS, "entry_threshold": 1.0}
        plan = portfolio.select_targets(scored, {"long_bias": 0.0, "gross_scale": 1.0}, {}, params, 3)
        self.assertEqual(len(plan["enter"]), 3)
        self.assertEqual(plan["enter"]["A"], "long")
        self.assertEqual(plan["enter"]["B"], "short")
        self.assertNotIn("D", plan["enter"])
        recent = int(time.time() * 1000) - 30 * HOUR
        held = {"D": {"side": "short", "opened_at_ms": recent}, "A": {"side": "long", "opened_at_ms": recent}}
        plan = portfolio.select_targets(scored, {"long_bias": -1.0, "gross_scale": 1.0}, held, params, 3)
        self.assertIn("D", plan["exit"])
        self.assertIn("A", plan["keep"])
        self.assertLessEqual(sum(1 for s in plan["enter"].values() if s == "long"), 1)

    def test_entry_ticket_matches_gate_arithmetic(self):
        info = {"score": 1.2, "z_momentum": 1.0, "z_carry": 0.5, "z_reversion": 0.1, "atr": 30.0, "vol": 0.6, "close": 3000.0}
        now = strategy_engine.now_dt()
        ticket = portfolio.entry_ticket("HG-20260907-01", "testnet", ACCOUNT, "ETH", "long", 3000.0, info, 10_000.0, POLICY, signals.DEFAULT_PARAMS, 4, now)
        self.assertEqual(ticket["side"], "buy")
        self.assertLess(ticket["stop"], ticket["entry"])
        self.assertAlmostEqual(ticket["risk_usd"], ticket["size"] * ticket["stressed_distance"], delta=0.05)
        self.assertAlmostEqual(ticket["notional_usd"], ticket["size"] * ticket["entry"], delta=0.5)
        self.assertGreaterEqual(ticket["stressed_distance"], abs(ticket["entry"] - ticket["stop"]))
        self.assertEqual(ticket["origin"], "strategist:hg-systematic")


class BacktestCase(unittest.TestCase):
    def test_runs_and_accounts_for_costs(self):
        coins = {name: synthetic_bars(900, i + 10, drift=d) for i, (name, d) in enumerate([("BTC", 0.0), ("A", 0.003), ("B", -0.003), ("C", 0.0), ("D", 0.001)])}
        funding = {c: [{"t": b["t"], "rate": 0.0000125} for b in bars] for c, bars in coins.items()}
        limits = {"max_risk_per_trade_pct": 0.5, "max_positions": 3, "max_notional_per_trade_usd": 5000, "max_leverage": 3, "max_slippage_bps": 10}
        result = backtest.run_backtest(coins, funding, limits, {**signals.DEFAULT_PARAMS, "entry_threshold": 0.5}, 10_000.0)
        summary = backtest.summarise(result)
        self.assertGreater(len(result["curve"]), 800)
        self.assertGreater(len(result["trades"]), 0)
        self.assertGreater(result["fees_paid"], 0)
        for trade in result["trades"]:
            self.assertGreaterEqual(trade["closed_t"], trade["opened_t"])
            self.assertAlmostEqual(trade["net"], trade["gross"] - trade["fees"] - trade["funding"], places=6)
        self.assertIn("out_of_sample", summary)
        self.assertIsInstance(backtest.render(summary), str)

    def test_stop_fills_worse_than_trigger(self):
        bars = synthetic_bars(400, 42)
        crash = dict(bars[-1], t=bars[-1]["t"] + HOUR)
        crash.update(o=crash["c"], l=crash["c"] * 0.5, c=crash["c"] * 0.6, h=crash["c"])
        coins = {"BTC": bars + [crash], "A": synthetic_bars(400, 43, drift=0.004) + [dict(crash, t=crash["t"])], "B": synthetic_bars(400, 44), "C": synthetic_bars(400, 45)}
        funding = {c: [] for c in coins}
        limits = {"max_risk_per_trade_pct": 0.5, "max_positions": 3, "max_notional_per_trade_usd": 5000, "max_leverage": 3, "max_slippage_bps": 10}
        params = {**signals.DEFAULT_PARAMS, "decision_interval_hours": 1, "min_hold_hours": 0, "entry_threshold": 0.5}
        result = backtest.run_backtest(coins, funding, limits, params, 10_000.0)
        stops = [t for t in result["trades"] if t["reason"] == "stop" and t["side"] == "long"]
        for trade in stops:
            self.assertLess(trade["exit"], trade["entry"])


class StrategyReviewCase(unittest.TestCase):
    def test_criteria_evaluation_names_failures(self):
        criteria = json.load(open(os.path.join(ROOT, "template", "strategy-criteria.json"), encoding="utf-8"))
        good = {"overall": {"trades": 100, "days": 200, "profit_factor": 1.4, "max_drawdown_pct": -6.0, "fees": 150.0}, "out_of_sample": {"total_return_pct": 4.0}}
        checks, failed = strategy_review.evaluate(good, [{"total_return_pct": 3.0}, {"total_return_pct": -2.0}], criteria)
        self.assertEqual(failed, [])
        bad = {"overall": {"trades": 12, "days": 200, "profit_factor": 0.9, "max_drawdown_pct": -22.0, "fees": 900.0}, "out_of_sample": {"total_return_pct": -3.0}}
        checks, failed = strategy_review.evaluate(bad, [{"total_return_pct": -15.0}, {"total_return_pct": -1.0}], criteria)
        for name in ("trades", "profit-factor", "drawdown", "fee-load", "out-of-sample", "robustness-worst", "robustness-fraction"):
            self.assertIn(name, failed)

    def test_perturbations_change_parameters(self):
        criteria = json.load(open(os.path.join(ROOT, "template", "strategy-criteria.json"), encoding="utf-8"))
        variants = strategy_review.perturbations(signals.DEFAULT_PARAMS, criteria)
        self.assertEqual(len(variants), 6)
        for label, params in variants:
            self.assertNotEqual(params, signals.DEFAULT_PARAMS, label)
            self.assertAlmostEqual(sum(params["weights"].values()), 1.0, places=6)

    def test_offline_review_signs_and_engine_accepts(self):
        root = tempfile.mkdtemp(prefix="hg-review-")
        try:
            os.makedirs(os.path.join(root, "data"))
            folder = os.path.join(root, "strategies", "agent-mom")
            os.makedirs(folder)
            with open(os.path.join(folder, "RULES.md"), "w", encoding="utf-8") as handle:
                handle.write("---\nname: agent-mom\nstatus: paper\n---\n")
            with open(os.path.join(folder, "params.json"), "w", encoding="utf-8") as handle:
                json.dump({"entry_threshold": 0.5, "min_bars": 150}, handle)
            coins = {name: synthetic_bars(1200, i + 30, drift=d) for i, (name, d) in enumerate([("BTC", 0.0), ("A", 0.003), ("B", -0.003), ("C", 0.0), ("D", 0.001)])}
            for coin, bars in coins.items():
                with open(os.path.join(root, "data", f"mainnet-{coin}-1h.json"), "w", encoding="utf-8") as handle:
                    json.dump(bars, handle)
            with open(os.path.join(root, "data", "mainnet-funding.json"), "w", encoding="utf-8") as handle:
                json.dump({c: [{"t": b["t"], "rate": 0.0000125} for b in bars] for c, bars in coins.items()}, handle)
            code = strategy_review.main(["--desk-root", root, "--strategy", "agent-mom", "--offline", "--json"])
            self.assertIn(code, (0, 1))
            review = json.load(open(os.path.join(folder, "review.json"), encoding="utf-8"))
            self.assertIn(review["verdict"], ("eligible", "rejected"))
            self.assertEqual(review["files_sha256"], strategies.files_digest(folder))
            loaded, reason = strategies.load_review(folder, policy_gate.gate_key(root), strategy_engine.now_dt())
            self.assertIsNotNone(loaded, reason)
            with open(os.path.join(folder, "params.json"), "a", encoding="utf-8") as handle:
                handle.write("\n")
            loaded, reason = strategies.load_review(folder, policy_gate.gate_key(root), strategy_engine.now_dt())
            self.assertIsNone(loaded)
            self.assertIn("changed", reason)
        finally:
            shutil.rmtree(root, ignore_errors=True)


class EngineTickCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="hg-engine-")
        os.makedirs(os.path.join(self.root, "strategies", "hg-systematic"))
        os.makedirs(os.path.join(self.root, "proposals"))
        policy = json.loads(json.dumps(POLICY))
        policy["limits"]["allowed_markets"] = ["*"]
        policy["limits"]["max_positions"] = 4
        with open(os.path.join(self.root, "autonomy.json"), "w", encoding="utf-8") as handle:
            json.dump(policy, handle)
        with open(os.path.join(self.root, "strategies", "hg-systematic", "RULES.md"), "w", encoding="utf-8") as handle:
            handle.write("---\nname: hg-systematic\nstatus: paper\n---\n")
        with open(os.path.join(self.root, "strategies", "hg-systematic", "params.json"), "w", encoding="utf-8") as handle:
            json.dump({"entry_threshold": 0.4}, handle)
        self.sign_review("hg-systematic")
        self.bars = {"BTC": synthetic_bars(400, 1), "UP": synthetic_bars(400, 2, drift=0.004), "DOWN": synthetic_bars(400, 3, drift=-0.004), "FLAT": synthetic_bars(400, 4)}
        rows = [{"coin": c, "szDecimals": 3, "maxLeverage": 20, "delisted": False, "markPx": b[-1]["c"], "midPx": b[-1]["c"], "oraclePx": b[-1]["c"], "funding": 0.0000125, "openInterest": 1e6, "dayNtlVlm": 5e8, "prevDayPx": 1} for c, b in self.bars.items()]
        self.state = {"marginSummary": {"accountValue": "10000.0"}, "assetPositions": []}
        self.orders: list = []
        self.calls: list = []
        self.patched = {
            "meta_and_ctxs": data.meta_and_ctxs, "clearinghouse_state": data.clearinghouse_state, "frontend_open_orders": data.frontend_open_orders,
            "all_mids": data.all_mids, "candles": data.candles, "funding_history": data.funding_history,
        }
        data.meta_and_ctxs = lambda network: rows
        data.clearinghouse_state = lambda network, account: self.state
        data.frontend_open_orders = lambda network, account: self.orders
        data.all_mids = lambda network: {c: b[-1]["c"] for c, b in self.bars.items()}
        data.candles = lambda network, coin, interval, start, end: [b for b in self.bars[coin] if b["t"] >= start]
        data.funding_history = lambda network, coin, start, end=None: [{"t": b["t"], "rate": 0.0000125} for b in self.bars[coin][-72:]]

    def sign_review(self, name: str, verdict: str = "eligible", summary: dict | None = None) -> None:
        folder = os.path.join(self.root, "strategies", name)
        key = policy_gate.gate_key(self.root)
        sha = strategies.files_digest(folder)
        at = strategy_engine.now_dt().strftime("%Y-%m-%dT%H:%M:%SZ")
        review_path = os.path.join(folder, "review" + ".json")
        with open(review_path, "w", encoding="utf-8") as handle:
            json.dump({"verdict": verdict, "reviewed_at": at, "files_sha256": sha, "failed": [], "summary": summary or {},
                       "token": strategies.review_token(key, sha, verdict, at)}, handle)

    def tearDown(self):
        for name, fn in self.patched.items():
            setattr(data, name, fn)
        shutil.rmtree(self.root, ignore_errors=True)

    def test_dry_tick_plans_entries_without_sending(self):
        code = strategy_engine.tick(self.root, dry=True, observe=False)
        self.assertEqual(code, 0)
        hb = json.load(open(os.path.join(self.root, "autonomy", "engine-heartbeat.json"), encoding="utf-8"))
        self.assertEqual(hb["status"], "observing")
        self.assertEqual(hb["sent"], 0)
        plan = hb["plans"]["hg-systematic"]["plan"]
        self.assertIn("UP", plan["enter"])
        self.assertEqual(plan["enter"]["UP"], "long")
        self.assertTrue(os.path.exists(os.path.join(self.root, "autonomy", "metrics.prom")))
        tickets = [f for f in os.listdir(os.path.join(self.root, "proposals")) if f.endswith(".ticket.json")]
        self.assertTrue(tickets)
        self.assertFalse(os.path.exists(os.path.join(self.root, "autonomy", "sends.jsonl")))
        uni = json.load(open(os.path.join(self.root, "autonomy", "universe.json"), encoding="utf-8"))
        self.assertIn("UP", uni["coins"])

    def test_unprotected_position_gets_protect_ticket_first(self):
        self.state["assetPositions"] = [{"position": {"coin": "FLAT", "szi": "5.0", "entryPx": str(self.bars["FLAT"][-1]["c"]), "unrealizedPnl": "1.0"}}]
        strategy_engine.tick(self.root, dry=True, observe=False)
        tickets = sorted(f for f in os.listdir(os.path.join(self.root, "proposals")) if f.endswith(".ticket.json"))
        first = json.load(open(os.path.join(self.root, "proposals", tickets[0]), encoding="utf-8"))
        self.assertEqual(first["kind"], "protect")
        self.assertEqual(first["market"], "FLAT")
        self.assertTrue(first["reduce_only"])
        hb = json.load(open(os.path.join(self.root, "autonomy", "engine-heartbeat.json"), encoding="utf-8"))
        self.assertEqual(hb["unprotected"], ["FLAT"])
        kinds = [json.load(open(os.path.join(self.root, "proposals", t), encoding="utf-8"))["kind"] for t in tickets]
        self.assertNotIn("entry", kinds)

    def test_mode_off_and_draft_status_do_nothing(self):
        with open(os.path.join(self.root, "strategies", "hg-systematic", "RULES.md"), "w", encoding="utf-8") as handle:
            handle.write("---\nstatus: draft\n---\n")
        strategy_engine.tick(self.root, dry=False, observe=True)
        hb = json.load(open(os.path.join(self.root, "autonomy", "engine-heartbeat.json"), encoding="utf-8"))
        self.assertEqual(hb["status"], "observing")
        self.assertIn("hg-systematic", hb["skipped"])

    def test_edited_strategy_voids_review_and_second_strategy_shares_slots(self):
        with open(os.path.join(self.root, "strategies", "hg-systematic", "params.json"), "w", encoding="utf-8") as handle:
            json.dump({"entry_threshold": 0.3}, handle)
        runnable, skipped = strategies.discover(self.root, policy_gate.gate_key(self.root), "testnet", strategy_engine.now_dt())
        self.assertEqual(runnable, [])
        self.assertIn("changed since the review", skipped[0]["reason"])
        self.sign_review("hg-systematic")
        second = os.path.join(self.root, "strategies", "agent-carry")
        os.makedirs(second)
        with open(os.path.join(second, "RULES.md"), "w", encoding="utf-8") as handle:
            handle.write("---\nname: agent-carry\nstatus: paper\nshare: 0.5\nallowed_markets: [UP, DOWN]\n---\n")
        with open(os.path.join(second, "params.json"), "w", encoding="utf-8") as handle:
            json.dump({"weights": {"momentum": 0.0, "carry": 1.0, "reversion": 0.0}, "entry_threshold": 0.4}, handle)
        self.sign_review("agent-carry")
        runnable, _ = strategies.discover(self.root, policy_gate.gate_key(self.root), "testnet", strategy_engine.now_dt())
        self.assertEqual([r["name"] for r in runnable], ["agent-carry", "hg-systematic"])
        self.assertEqual(runnable[0]["allowed_markets"], ["UP", "DOWN"])
        slots = strategies.allocate_slots(runnable, 4)
        self.assertEqual(sum(slots.values()), 4)
        self.assertGreater(slots["hg-systematic"], slots["agent-carry"])
        strategy_engine.tick(self.root, dry=True, observe=False)
        hb = json.load(open(os.path.join(self.root, "autonomy", "engine-heartbeat.json"), encoding="utf-8"))
        self.assertEqual(set(hb["plans"]), {"agent-carry", "hg-systematic"})
        self.assertEqual(set(hb["strategies"]), {"agent-carry", "hg-systematic"})
        self.assertEqual(strategy_engine.tick(self.root, dry=True, observe=False), 0)

    def test_live_needs_a_ready_paper_record(self):
        runnable, skipped = strategies.discover(self.root, policy_gate.gate_key(self.root), "mainnet", strategy_engine.now_dt())
        self.assertEqual(runnable, [])
        self.assertIn("mainnet", skipped[0]["reason"])
        folder = os.path.join(self.root, "strategies", "hg-systematic")
        with open(os.path.join(folder, "RULES.md"), "w", encoding="utf-8") as handle:
            handle.write("---\nname: hg-systematic\nstatus: live\n---\n")
        self.sign_review("hg-systematic")
        runnable, skipped = strategies.discover(self.root, policy_gate.gate_key(self.root), "mainnet", strategy_engine.now_dt())
        self.assertEqual(runnable, [])
        self.assertIn("paper record", skipped[0]["reason"])
        self.sign_review("hg-systematic", summary={"overall": {"trades": 128, "win_rate_pct": 36.0, "avg_hold_hours": 79.0, "max_drawdown_pct": -5.1, "exits": {"stop": 70, "signal": 31}}})
        events = policy_gate.state_path(self.root, policy_gate.EVENTS_LOG)
        base = strategy_engine.now_dt()
        for i in range(24):
            at = (base + datetime.timedelta(hours=8 * i + 1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            pnl = 12.0 if i % 3 == 0 else -6.0
            policy_gate.append_jsonl(events, {"type": "realised_gain" if pnl > 0 else "realised_loss", "at": at, "pnl_usd": pnl, "strategy": "hg-systematic",
                                              "network": "testnet", "hold_hours": 75.0, "exit": "stop" if pnl < 0 else "signal", "adopted": False, "coin": "ETH"})
        code = paper_record.main(["--desk-root", self.root, "--strategy", "hg-systematic", "--equity", "10000", "--json"])
        record_path = os.path.join(folder, "paper-record.json")
        with open(record_path, encoding="utf-8") as handle:
            record = json.load(handle)
        self.assertEqual(code, 0, record["failed"])
        runnable, _ = strategies.discover(self.root, policy_gate.gate_key(self.root), "mainnet", strategy_engine.now_dt())
        self.assertEqual(runnable[0]["status"], "live")
        record["token"] = "0" * 64
        with open(record_path, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        runnable, skipped = strategies.discover(self.root, policy_gate.gate_key(self.root), "mainnet", strategy_engine.now_dt())
        self.assertEqual(runnable, [])
        self.assertIn("token", skipped[0]["reason"])

    def test_alert_writes_log_without_webhook(self):
        os.environ.pop("HYPERGROK_ALERT_WEBHOOK", None)
        self.assertFalse(alerts.send(self.root, "halt", "test"))
        rows = open(os.path.join(self.root, "autonomy", "alerts.jsonl"), encoding="utf-8").read().strip().splitlines()
        self.assertEqual(json.loads(rows[-1])["kind"], "halt")
        policy = json.load(open(os.path.join(self.root, "autonomy.json"), encoding="utf-8"))
        policy["mode"] = "off"
        json.dump(policy, open(os.path.join(self.root, "autonomy.json"), "w", encoding="utf-8"))
        self.assertEqual(strategy_engine.tick(self.root, dry=False, observe=False), 0)
        hb = json.load(open(os.path.join(self.root, "autonomy", "engine-heartbeat.json"), encoding="utf-8"))
        self.assertEqual(hb["status"], "off")

    def test_three_unavailable_reads_halt_a_trading_desk(self):
        def boom(network, account):
            raise data.DataError("simulated outage")
        data.clearinghouse_state = boom
        for _ in range(3):
            strategy_engine.tick(self.root, dry=False, observe=True)
        self.assertTrue(os.path.exists(os.path.join(self.root, "autonomy", "HALT")))


if __name__ == "__main__":
    unittest.main(verbosity=1)
