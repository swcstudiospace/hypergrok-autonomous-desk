#!/usr/bin/env python3
"""Offline tests for the policy gate and kill switch. Stdlib only; no network."""

from __future__ import annotations

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kill_switch  # noqa: E402
import policy_gate  # noqa: E402

NOW = "2026-09-07T14:15:00Z"
ACCOUNT = "0x" + "ab" * 20

POLICY = {
    "version": 1,
    "mode": "testnet",
    "account": ACCOUNT,
    "originate": True,
    "cycle_interval_minutes": 15,
    "limits": {
        "max_risk_per_trade_pct": 0.5,
        "max_total_open_risk_pct": 2.0,
        "max_leverage": 3,
        "max_positions": 3,
        "max_notional_per_trade_usd": 2000,
        "allowed_markets": ["BTC", "ETH", "SOL"],
        "daily_loss_stop_pct": 2.0,
        "max_sends_per_hour": 4,
        "max_sends_per_day": 20,
        "cooldown_after_loss_minutes": 30,
        "ticket_max_age_minutes": 30,
        "max_slippage_bps": 10,
    },
}

TICKET = {
    "id": "HG-20260907-01",
    "network": "testnet",
    "account": ACCOUNT,
    "market": "ETH",
    "side": "buy",
    "size": 0.4827,
    "entry": 3000.0,
    "tif": "Gtc",
    "reduce_only": False,
    "stop": 2900.0,
    "take_profit": None,
    "leverage": 3,
    "margin_mode": "cross",
    "notional_usd": 1448.1,
    "risk_usd": 51.0,
    "equity_usd": 10200.0,
    "stressed_distance": 105.65,
    "slippage_bps": 10,
    "risk_pass_at": "2026-09-07T14:12:00Z",
    "expires_at": "2026-09-07T14:42:00Z",
    "limits_version": "v3",
    "origin": "strategist:funding-mean-reversion",
}

STATE = {"marginSummary": {"accountValue": "10200.0", "totalMarginUsed": "0.0"}, "assetPositions": []}
ORDERS: list = []


class GateCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="hg-gate-")
        os.makedirs(os.path.join(self.root, "proposals"))
        self.write("autonomy.json", POLICY)
        self.state_path = self.write("state.json", STATE)
        self.orders_path = self.write("orders.json", ORDERS)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def write(self, rel, data):
        path = os.path.join(self.root, rel)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        return path

    def ticket(self, **overrides):
        data = copy.deepcopy(TICKET)
        data.update(overrides)
        return self.write(f"proposals/{data['id']}.ticket.json", data)

    def run_check(self, ticket_path, now=NOW, state=None, orders=None):
        return policy_gate.check(self.root, ticket_path, policy_gate.parse_time(now), state or self.state_path, orders or self.orders_path)

    def failed(self, result):
        return set(result["failed"])

    def test_clean_ticket_passes_and_writes_verifiable_approval(self):
        path = self.ticket()
        result = self.run_check(path)
        self.assertEqual(result["verdict"], "PASS", result["failed"])
        approval = policy_gate.load_json(result["approval_path"])
        self.assertEqual(approval["id"], TICKET["id"])
        self.assertEqual(approval["expires_at"], "2026-09-07T14:25:00Z")
        verdict = policy_gate.verify(self.root, path, policy_gate.parse_time(NOW))
        self.assertTrue(verdict["valid"], verdict)

    def test_edited_ticket_invalidates_approval(self):
        path = self.ticket()
        self.run_check(path)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n")
        verdict = policy_gate.verify(self.root, path, policy_gate.parse_time(NOW))
        self.assertFalse(verdict["valid"])
        self.assertIn("changed", verdict["reason"])

    def test_forged_token_is_rejected(self):
        path = self.ticket()
        result = self.run_check(path)
        approval = policy_gate.load_json(result["approval_path"])
        approval["token"] = "0" * 64
        with open(result["approval_path"], "w", encoding="utf-8") as handle:
            json.dump(approval, handle)
        verdict = policy_gate.verify(self.root, path, policy_gate.parse_time(NOW))
        self.assertFalse(verdict["valid"])
        self.assertIn("token", verdict["reason"])

    def test_approval_expires_after_ten_minutes(self):
        path = self.ticket()
        self.run_check(path)
        verdict = policy_gate.verify(self.root, path, policy_gate.parse_time("2026-09-07T14:26:00Z"))
        self.assertFalse(verdict["valid"])
        self.assertIn("expired", verdict["reason"])

    def test_mode_off_blocks_everything(self):
        policy = copy.deepcopy(POLICY)
        policy["mode"] = "off"
        self.write("autonomy.json", policy)
        result = self.run_check(self.ticket())
        self.assertIn("mode", self.failed(result))

    def test_network_mismatch_fails(self):
        result = self.run_check(self.ticket(network="mainnet"))
        self.assertIn("network", self.failed(result))

    def test_policy_looser_than_ceiling_is_rejected_outright(self):
        policy = copy.deepcopy(POLICY)
        policy["limits"]["max_risk_per_trade_pct"] = 5.0
        self.write("autonomy.json", policy)
        with self.assertRaises(policy_gate.GateError) as ctx:
            self.run_check(self.ticket())
        self.assertIn("ceiling", str(ctx.exception))

    def test_market_not_allowed(self):
        result = self.run_check(self.ticket(market="DOGE"))
        self.assertIn("market", self.failed(result))

    def test_risk_above_limit(self):
        result = self.run_check(self.ticket(size=0.9654, notional_usd=2896.2, risk_usd=102.0))
        self.assertIn("risk-per-trade", self.failed(result))
        self.assertIn("max-notional", self.failed(result))

    def test_risk_arithmetic_must_match(self):
        result = self.run_check(self.ticket(risk_usd=20.0))
        self.assertIn("risk-arithmetic", self.failed(result))

    def test_stop_on_wrong_side(self):
        result = self.run_check(self.ticket(stop=3100.0))
        self.assertIn("stop-side", self.failed(result))

    def test_expired_and_stale_tickets_fail(self):
        result = self.run_check(self.ticket(), now="2026-09-07T14:50:00Z")
        self.assertIn("expiry", self.failed(result))
        self.assertIn("ticket-age", self.failed(result))

    def test_halt_blocks_new_risk_but_not_reduce_only(self):
        kill_switch.halt(self.root, "test", "user")
        self.assertIn("halt", self.failed(self.run_check(self.ticket())))
        state = {"marginSummary": {"accountValue": "10200.0"}, "assetPositions": [
            {"position": {"coin": "ETH", "szi": "0.4827", "entryPx": "3000.0"}}]}
        state_path = self.write("state-pos.json", state)
        close = self.ticket(id="HG-20260907-01-B", reduce_only=True, side="sell", stop=None, tif="Ioc")
        result = self.run_check(close, state=state_path)
        self.assertEqual(result["verdict"], "PASS", result["failed"])
        self.assertEqual(kill_switch.status(self.root), 1)
        self.assertEqual(kill_switch.main(["resume", "--desk-root", self.root, "--by", "desk"]), 2)
        self.assertEqual(kill_switch.resume(self.root, "Ove"), 0)
        self.assertEqual(kill_switch.status(self.root), 0)

    def test_unprotected_position_blocks_new_risk(self):
        state = {"marginSummary": {"accountValue": "10200.0"}, "assetPositions": [
            {"position": {"coin": "SOL", "szi": "10.0", "entryPx": "150.0"}}]}
        result = self.run_check(self.ticket(), state=self.write("s.json", state))
        self.assertIn("protection", self.failed(result))
        orders = [{"coin": "SOL", "isTrigger": True, "reduceOnly": True, "side": "A", "sz": "10.0",
                   "triggerPx": "145.0", "orderType": "Stop Market", "isPositionTpsl": False}]
        result = self.run_check(self.ticket(), state=self.write("s.json", state), orders=self.write("o.json", orders))
        self.assertEqual(result["verdict"], "PASS", result["failed"])

    def test_open_risk_and_position_count(self):
        state = {"marginSummary": {"accountValue": "10200.0"}, "assetPositions": [
            {"position": {"coin": "SOL", "szi": "60.0", "entryPx": "150.0"}}]}
        orders = [{"coin": "SOL", "isTrigger": True, "reduceOnly": True, "side": "A", "sz": "60.0",
                   "triggerPx": "145.0", "orderType": "Stop Market"}]
        result = self.run_check(self.ticket(), state=self.write("s.json", state), orders=self.write("o.json", orders))
        self.assertIn("open-risk", self.failed(result))
        policy = copy.deepcopy(POLICY)
        policy["limits"]["max_positions"] = 1
        self.write("autonomy.json", policy)
        orders[0]["triggerPx"] = "149.5"
        result = self.run_check(self.ticket(), state=self.write("s.json", state), orders=self.write("o.json", orders))
        self.assertIn("positions", self.failed(result))

    def test_daily_loss_stop(self):
        self.run_check(self.ticket())
        down = {"marginSummary": {"accountValue": "9900.0"}, "assetPositions": []}
        result = self.run_check(self.ticket(id="HG-20260907-02", equity_usd=9900.0), state=self.write("d.json", down))
        self.assertIn("daily-loss", self.failed(result))

    def test_send_ledger_blocks_duplicates_and_rates(self):
        ledger = policy_gate.state_path(self.root, policy_gate.SENDS_LEDGER)
        policy_gate.append_jsonl(ledger, {"id": TICKET["id"], "sent_at": "2026-09-07T14:00:00Z"})
        result = self.run_check(self.ticket())
        self.assertIn("not-sent", self.failed(result))
        for i in range(3):
            policy_gate.append_jsonl(ledger, {"id": f"X{i}", "sent_at": "2026-09-07T13:50:00Z"})
        result = self.run_check(self.ticket(id="HG-20260907-09"))
        self.assertIn("rate-hour", self.failed(result))

    def test_cooldown_after_loss(self):
        policy_gate.append_jsonl(policy_gate.state_path(self.root, policy_gate.EVENTS_LOG),
                                 {"type": "realised_loss", "at": "2026-09-07T14:00:00Z"})
        self.assertIn("cooldown", self.failed(self.run_check(self.ticket())))

    def test_originate_false_requires_user_origin(self):
        policy = copy.deepcopy(POLICY)
        policy["originate"] = False
        self.write("autonomy.json", policy)
        self.assertIn("origin", self.failed(self.run_check(self.ticket())))
        self.assertEqual(self.run_check(self.ticket(origin="user"))["verdict"], "PASS")

    def test_cancel_ticket_needs_a_resting_oid(self):
        cancel = self.ticket(id="HG-20260907-05", kind="cancel", reduce_only=True, side="sell", stop=None, oid=1839201122)
        result = self.run_check(cancel)
        self.assertIn("cancel-resting", self.failed(result))
        orders = [{"coin": "ETH", "oid": 1839201122, "isTrigger": True, "reduceOnly": True, "side": "A", "sz": "0.4827", "triggerPx": "2900.0", "orderType": "Stop Market"}]
        result = self.run_check(cancel, orders=self.write("o.json", orders))
        self.assertEqual(result["verdict"], "PASS", result["failed"])
        with self.assertRaises(policy_gate.GateError):
            self.run_check(self.ticket(id="HG-20260907-06", kind="cancel", reduce_only=True, stop=None))

    def test_unavailable_state_is_an_error_not_a_pass(self):
        with self.assertRaises(policy_gate.GateError):
            self.run_check(self.ticket(), state=self.write("bad.json", {"oops": True}))

    def test_missing_policy_is_an_error(self):
        os.remove(os.path.join(self.root, "autonomy.json"))
        with self.assertRaises(policy_gate.GateError):
            self.run_check(self.ticket())

    def test_cli_exit_codes(self):
        path = self.ticket()
        argv = ["check", "--desk-root", self.root, "--ticket", path, "--now", NOW, "--state", self.state_path, "--orders", self.orders_path]
        self.assertEqual(policy_gate.main(argv), 0)
        self.assertEqual(policy_gate.main(["verify", "--desk-root", self.root, "--ticket", path, "--now", NOW]), 0)
        self.assertEqual(policy_gate.main(["policy", "--desk-root", self.root]), 0)
        bad = self.ticket(id="HG-20260907-03", market="DOGE")
        self.assertEqual(policy_gate.main(argv[:4] + [bad] + argv[5:]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
