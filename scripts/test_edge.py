#!/usr/bin/env python3
"""Offline tests for the v2.4 additions: bar-agnostic signals, new factors, risk ladder, liquidity deferral,
execution statistics, correlation. No network, no key."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import execution_stats  # noqa: E402
import policy_gate  # noqa: E402
import strategy_correlation  # noqa: E402
import strategy_engine  # noqa: E402
import strategy_review  # noqa: E402
from engine import backtest, data, risk, signals, strategies  # noqa: E402
from test_engine import HOUR, synthetic_bars  # noqa: E402
from test_policy_gate import ACCOUNT, POLICY, STATE, TICKET  # noqa: E402


def four_hour(bars: list[dict]) -> list[dict]:
    out = []
    for i in range(0, len(bars) - 3, 4):
        chunk = bars[i:i + 4]
        out.append({"t": chunk[0]["t"], "o": chunk[0]["o"], "h": max(b["h"] for b in chunk), "l": min(b["l"] for b in chunk), "c": chunk[-1]["c"], "v": sum(b["v"] for b in chunk)})
    return out


class BarAgnosticCase(unittest.TestCase):
    def test_windows_scale_with_bar_hours(self):
        hourly = synthetic_bars(1600, 7, drift=0.001)
        s1 = signals.precompute_series(hourly, {"bar_hours": 1})
        s4 = signals.precompute_series(four_hour(hourly), {"bar_hours": 4})
        self.assertEqual(signals.bars_for(168, 4), 42)
        self.assertEqual(signals.bars_for(24, 1), 24)
        self.assertAlmostEqual(s1["vol"][-1], s4["vol"][-1], delta=max(s1["vol"][-1], s4["vol"][-1]) * 0.6)
        f1 = signals.factors_at(s1, len(s1["close"]) - 1, [], {"bar_hours": 1})
        f4 = signals.factors_at(s4, len(s4["close"]) - 1, [], {"bar_hours": 4})
        self.assertIsNotNone(f1)
        self.assertIsNotNone(f4)
        self.assertEqual((f1["raw_momentum"] > 0), (f4["raw_momentum"] > 0))

    def test_breakout_factor_fires_only_outside_the_range(self):
        bars = synthetic_bars(400, 8, vol=0.002)
        series = signals.precompute_series(bars)
        inside = signals.breakout_at(series, len(bars) - 1)
        spike = dict(bars[-1], t=bars[-1]["t"] + HOUR)
        spike.update(o=spike["c"], c=spike["c"] * 1.05, h=spike["c"] * 1.05)
        series2 = signals.precompute_series(bars + [spike])
        self.assertGreater(signals.breakout_at(series2, len(bars)), 0.0)
        self.assertGreaterEqual(abs(signals.breakout_at(series2, len(bars))), abs(inside))

    def test_oi_change_needs_history_and_is_renormalised(self):
        t = 1_700_000_000_000
        self.assertIsNone(signals.oi_change([], t, 24))
        self.assertIsNone(signals.oi_change([(t - HOUR, 100.0)], t, 24))
        points = [(t - 30 * HOUR, 100.0), (t - 1 * HOUR, 110.0)]
        self.assertAlmostEqual(signals.oi_change(points, t, 24), 0.0953, places=3)
        factors = {c: {"raw_momentum": m, "raw_carry": 0.0, "raw_reversion": 0.0, "raw_breakout": 0.0, "raw_oi_change": o, "oi_available": avail, "close": 1, "atr": 1, "vol": 1}
                   for c, m, o, avail in (("A", 1.0, 0.5, True), ("B", 0.0, -0.5, True), ("C", -1.0, 0.0, False))}
        scored = signals.combine(factors, {"weights": {"momentum": 0.5, "carry": 0.0, "reversion": 0.0, "breakout": 0.0, "oi_change": 0.5}})
        self.assertEqual(scored["C"]["z_oi_change"], 0.0)
        self.assertLess(scored["C"]["score"], scored["A"]["score"])
        unweighted = signals.combine(factors, {"weights": {"momentum": 1.0, "carry": 0.0, "reversion": 0.0, "breakout": 0.0, "oi_change": 0.0}})
        self.assertNotIn("oi_change", [k for k in unweighted["A"] if k.startswith("z_") and unweighted["A"][k] != 0.0 and k != "z_momentum"])

    def test_backtest_runs_on_four_hour_bars_with_funding(self):
        hourly = {name: synthetic_bars(2400, i + 20, drift=d) for i, (name, d) in enumerate([("BTC", 0.0), ("A", 0.002), ("B", -0.002), ("C", 0.0)])}
        bars = {c: four_hour(b) for c, b in hourly.items()}
        funding = {c: [{"t": b["t"], "rate": 0.0001} for b in hb] for c, hb in hourly.items()}
        limits = {"max_risk_per_trade_pct": 0.5, "max_positions": 3, "max_notional_per_trade_usd": 5000, "max_leverage": 3, "max_slippage_bps": 10}
        result = backtest.run_backtest(bars, funding, limits, {**signals.DEFAULT_PARAMS, "bar_hours": 4, "entry_threshold": 0.5}, 10_000.0)
        summary = backtest.summarise(result)
        self.assertEqual(summary["bar_hours"], 4.0)
        self.assertGreater(len(result["trades"]), 0)
        longs = [t for t in result["trades"] if t["side"] == "long"]
        self.assertTrue(all(t["funding"] > 0 for t in longs), "longs pay positive funding, summed over the four hours of each bar")


class LadderCase(unittest.TestCase):
    def test_scale_and_validation(self):
        ladder = [{"drawdown_pct": 3, "scale": 0.5}, {"drawdown_pct": 6, "scale": 0.25}]
        self.assertEqual(risk.ladder_scale(10_000, 10_000, ladder), (1.0, 0.0))
        self.assertEqual(risk.ladder_scale(10_000, 9_650, ladder)[0], 0.5)
        self.assertEqual(risk.ladder_scale(10_000, 9_300, ladder)[0], 0.25)
        self.assertEqual(risk.ladder_scale(10_000, 9_800, ladder)[0], 1.0)
        self.assertEqual(risk.validate_ladder(ladder), [])
        self.assertTrue(risk.validate_ladder([{"drawdown_pct": 6, "scale": 0.5}, {"drawdown_pct": 3, "scale": 0.2}]))
        self.assertTrue(risk.validate_ladder([{"drawdown_pct": 3, "scale": 1.5}]))

    def test_gate_scales_the_budget_in_drawdown(self):
        root = tempfile.mkdtemp(prefix="hg-ladder-")
        try:
            os.makedirs(os.path.join(root, "proposals"))
            policy = json.loads(json.dumps(POLICY))
            policy["limits"]["risk_ladder"] = [{"drawdown_pct": 3, "scale": 0.5}]
            policy["limits"]["daily_loss_stop_pct"] = 5.0
            with open(os.path.join(root, "autonomy.json"), "w", encoding="utf-8") as handle:
                json.dump(policy, handle)
            ticket_path = os.path.join(root, "proposals", "HG-20260907-01.ticket.json")
            with open(ticket_path, "w", encoding="utf-8") as handle:
                json.dump(TICKET, handle)
            peak_state = os.path.join(root, "peak.json")
            with open(peak_state, "w", encoding="utf-8") as handle:
                json.dump({"marginSummary": {"accountValue": "10600.0"}, "assetPositions": []}, handle)
            orders = os.path.join(root, "orders.json")
            with open(orders, "w", encoding="utf-8") as handle:
                json.dump([], handle)
            now = policy_gate.parse_time("2026-09-07T14:15:00Z")
            with open(os.path.join(root, "proposals", "HG-20260907-00.ticket.json"), "w", encoding="utf-8") as handle:
                json.dump(dict(TICKET, id="HG-20260907-00", equity_usd=10600.0, risk_usd=51.0), handle)
            policy_gate.check(root, os.path.join(root, "proposals", "HG-20260907-00.ticket.json"), now, peak_state, orders)
            state = os.path.join(root, "state.json")
            with open(state, "w", encoding="utf-8") as handle:
                json.dump(STATE, handle)
            result = policy_gate.check(root, ticket_path, now, state, orders)
            gate = next(g for g in result["gates"] if g["gate"] == "risk-per-trade")
            self.assertFalse(gate["ok"], gate)
            self.assertIn("ladder 0.5", gate["detail"])
            with open(ticket_path, "w", encoding="utf-8") as handle:
                json.dump(dict(TICKET, size=0.2413, notional_usd=723.9, risk_usd=25.49), handle)
            result = policy_gate.check(root, ticket_path, now, state, orders)
            self.assertEqual(result["verdict"], "PASS", result["failed"])
        finally:
            shutil.rmtree(root, ignore_errors=True)


class LiquidityCase(unittest.TestCase):
    def test_thin_book_defers_the_entry_and_keeps_the_decision_open(self):
        from test_engine import EngineTickCase
        case = EngineTickCase("test_dry_tick_plans_entries_without_sending")
        case.setUp()
        try:
            policy = json.load(open(os.path.join(case.root, "autonomy.json"), encoding="utf-8"))
            policy["limits"]["min_depth_multiple"] = 20
            with open(os.path.join(case.root, "autonomy.json"), "w", encoding="utf-8") as handle:
                json.dump(policy, handle)
            original = data.l2_depth
            data.l2_depth = lambda network, coin, bps=10.0: {"mid": 100.0, "bid_usd": 50.0, "ask_usd": 50.0, "spread_bps": 1.0, "bps": bps}
            try:
                strategy_engine.tick(case.root, dry=True, observe=False)
                log = open(os.path.join(case.root, "autonomy", "engine.log"), encoding="utf-8").read()
                self.assertIn("thin book", log)
                self.assertIn("left open", log)
                state = json.load(open(os.path.join(case.root, "autonomy", "engine-state.json"), encoding="utf-8"))
                self.assertEqual(state.get("last_decision", {}), {})
                data.l2_depth = lambda network, coin, bps=10.0: {"mid": 100.0, "bid_usd": 1e9, "ask_usd": 1e9, "spread_bps": 1.0, "bps": bps}
                strategy_engine.tick(case.root, dry=True, observe=False)
                state = json.load(open(os.path.join(case.root, "autonomy", "engine-state.json"), encoding="utf-8"))
                self.assertIn("hg-systematic", state.get("last_decision", {}))
            finally:
                data.l2_depth = original
        finally:
            case.tearDown()


class ExecutionStatsCase(unittest.TestCase):
    def test_controller_moves_offset_toward_the_mid_when_fills_are_scarce(self):
        root = tempfile.mkdtemp(prefix="hg-exec-")
        try:
            os.makedirs(os.path.join(root, "proposals"))
            for i in range(6):
                filled = i < 1
                steps = [{"step": "maker-post", "at": "2026-09-07T10:00:00Z"}, {"step": "maker-wait", "at": "2026-09-07T10:00:40Z", "state": {"status": "filled" if filled else "open"}}]
                if not filled:
                    steps += [{"step": "maker-cancel", "at": "2026-09-07T10:00:46Z"}, {"step": "taker-fallback", "at": "2026-09-07T10:00:47Z"}]
                with open(os.path.join(root, "proposals", f"HG-{i}.execution.json"), "w", encoding="utf-8") as handle:
                    json.dump({"orders": [{"coin": "ETH"}], "execution_plan": {"style": "maker-first", "maker_offset_bps": 1.0, "maker_wait_s": 45}, "steps": steps}, handle)
            self.assertEqual(execution_stats.main(["--desk-root", root]), 0)
            out = json.load(open(os.path.join(root, "autonomy", "execution-stats.json"), encoding="utf-8"))
            self.assertEqual(out["markets"]["ETH"]["posts"], 6)
            rec = out["recommended"]["ETH"]
            self.assertEqual(rec["maker_offset_bps"], 0.75)
            self.assertGreaterEqual(rec["maker_wait_s"], 60)
        finally:
            shutil.rmtree(root, ignore_errors=True)


class CorrelationCase(unittest.TestCase):
    def test_daily_returns_and_correlation(self):
        a = {"curve": [(i * 24 * HOUR, 100.0 * (1.001 ** i)) for i in range(40)]}
        b = {"curve": [(i * 24 * HOUR, 100.0 * (0.999 ** i)) for i in range(40)]}
        ra, rb = backtest.daily_returns(a), backtest.daily_returns(b)
        self.assertEqual(len(ra), 39)
        self.assertIsNone(backtest.correlation(ra, rb))
        c = {"curve": [(i * 24 * HOUR, 100.0 + (i % 3) - (i % 5)) for i in range(40)]}
        d = {"curve": [(i * 24 * HOUR, 200.0 + 2 * ((i % 3) - (i % 5))) for i in range(40)]}
        corr = backtest.correlation(backtest.daily_returns(c), backtest.daily_returns(d))
        self.assertGreater(corr, 0.95)
        root = tempfile.mkdtemp(prefix="hg-corr-")
        try:
            for name, curve in (("one", c["curve"]), ("two", d["curve"])):
                os.makedirs(os.path.join(root, "strategies", name))
                with open(os.path.join(root, "strategies", name, "review" + ".json"), "w", encoding="utf-8") as handle:
                    json.dump({"curve": curve, "summary": {"overall": {"total_return_pct": 1.0, "max_drawdown_pct": -1.0}}}, handle)
            self.assertEqual(strategy_correlation.main(["--desk-root", root]), 0)
        finally:
            shutil.rmtree(root, ignore_errors=True)


class WideUniverseCase(unittest.TestCase):
    def test_not_wider_run_is_no_evidence(self):
        with open(os.path.join(ROOT, "template", "strategy-criteria.json"), encoding="utf-8") as handle:
            criteria = json.load(handle)
        overall = {"trades": 100, "days": 200.0, "profit_factor": 1.3, "max_drawdown_pct": -8.0, "fees": 100.0, "total_return_pct": 5.0}
        summary = {"overall": overall, "out_of_sample": {"total_return_pct": 2.0}, "recent": {"total_return_pct": 1.0},
                   "long_history": {**overall, "coins": 15, "bar_hours": 4, "days": 833.0},
                   "wide_universe": {**overall, "coins": 15, "base_coins": 15, "total_return_pct": -20.0}}
        checks, failed = strategy_review.evaluate(summary, [], criteria)
        wide = next(c for c in checks if c["check"] == "wide-universe")
        self.assertTrue(wide["ok"])
        self.assertIn("no separate evidence", wide["detail"])
        summary["wide_universe"]["coins"] = 32
        checks, failed = strategy_review.evaluate(summary, [], criteria)
        self.assertIn("wide-universe", failed)
        self.assertIn("long_history", criteria)
        self.assertEqual(criteria["wide_universe"]["min_day_volume_usd"], 5000000)


if __name__ == "__main__":
    unittest.main(verbosity=1)
