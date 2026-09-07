#!/usr/bin/env python3
"""Offline tests for desk_send.py: order construction, price checks and refusals. No network, no key."""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import desk_send  # noqa: E402
from test_policy_gate import ACCOUNT, POLICY, TICKET  # noqa: E402


class BuildOrdersCase(unittest.TestCase):
    def test_entry_with_stop_is_normal_tpsl(self):
        orders, grouping = desk_send.build_orders(TICKET, 4, 3000.0)
        self.assertEqual(grouping, "normalTpsl")
        self.assertEqual(len(orders), 2)
        entry, stop = orders
        self.assertTrue(entry["is_buy"] and not entry["reduce_only"])
        self.assertEqual(entry["order_type"], {"limit": {"tif": "Gtc"}})
        self.assertEqual(entry["sz"], 0.4827)
        self.assertFalse(stop["is_buy"])
        self.assertTrue(stop["reduce_only"])
        self.assertEqual(stop["order_type"]["trigger"]["triggerPx"], 2900.0)
        self.assertLess(stop["limit_px"], 2900.0)
        self.assertEqual(stop["limit_px"], 2755.0)
        self.assertNotEqual(entry["cloid"], stop["cloid"])
        for cloid in (entry["cloid"], stop["cloid"]):
            self.assertRegex(cloid, r"^0x[0-9a-f]{32}$")

    def test_entry_with_take_profit_has_three_legs(self):
        orders, grouping = desk_send.build_orders(dict(TICKET, take_profit=3300.0), 4, 3000.0)
        self.assertEqual(grouping, "normalTpsl")
        self.assertEqual([o["order_type"].get("trigger", {}).get("tpsl") for o in orders], [None, "tp", "sl"])
        self.assertEqual(orders[1]["limit_px"], 3267.0)

    def test_short_entry_mirrors_sides(self):
        short = dict(TICKET, side="sell", stop=3100.0)
        orders, _ = desk_send.build_orders(short, 4, 3000.0)
        self.assertFalse(orders[0]["is_buy"])
        self.assertTrue(orders[1]["is_buy"])
        self.assertGreater(orders[1]["limit_px"], 3100.0)

    def test_close_is_reduce_only_ioc_at_slippage_bound(self):
        close = dict(TICKET, reduce_only=True, side="sell", stop=None, tif="Ioc", slippage_bps=20)
        orders, grouping = desk_send.build_orders(close, 4, 3000.0)
        self.assertEqual(grouping, "na")
        self.assertEqual(desk_send.ticket_kind(close), "close")
        self.assertEqual(orders[0]["order_type"], {"limit": {"tif": "Ioc"}})
        self.assertTrue(orders[0]["reduce_only"])
        self.assertEqual(orders[0]["limit_px"], 2994.0)

    def test_protect_is_standalone_reduce_only_stop(self):
        protect = dict(TICKET, reduce_only=True, side="sell", stop=2900.0)
        orders, grouping = desk_send.build_orders(protect, 4, 3000.0)
        self.assertEqual(grouping, "na")
        self.assertEqual(desk_send.ticket_kind(protect), "protect")
        self.assertEqual(orders[0]["order_type"]["trigger"]["tpsl"], "sl")
        self.assertTrue(orders[0]["reduce_only"])

    def test_size_rounds_down_never_up(self):
        orders, _ = desk_send.build_orders(dict(TICKET, size=0.48279), 4, 3000.0)
        self.assertEqual(orders[0]["sz"], 0.4827)
        with self.assertRaises(SystemExit):
            desk_send.build_orders(dict(TICKET, size=0.00001), 4, 3000.0)

    def test_price_rounding(self):
        self.assertEqual(desk_send.round_px(4, 3000.123456), 3000.1)
        self.assertEqual(desk_send.round_px(0, 0.123456789), 0.12346)
        self.assertEqual(desk_send.round_px(5, 0.123456789), 0.1)
        self.assertEqual(desk_send.round_px(5, 123456.7), 123457.0)


class PriceCheckCase(unittest.TestCase):
    def test_entry_within_tolerance(self):
        ok, _ = desk_send.price_still_valid(TICKET, 3002.0)
        self.assertTrue(ok)
        ok, detail = desk_send.price_still_valid(TICKET, 3010.0)
        self.assertFalse(ok)
        self.assertIn("bps", detail)

    def test_protect_must_be_on_correct_side_of_mid(self):
        protect = dict(TICKET, reduce_only=True, side="sell", stop=2900.0)
        self.assertTrue(desk_send.price_still_valid(protect, 3000.0)[0])
        self.assertFalse(desk_send.price_still_valid(protect, 2800.0)[0])

    def test_close_always_passes_price_check(self):
        close = dict(TICKET, reduce_only=True, side="sell", stop=None, tif="Ioc")
        self.assertTrue(desk_send.price_still_valid(close, 1.0)[0])


class RefusalCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="hg-send-")
        os.makedirs(os.path.join(self.root, "proposals"))
        with open(os.path.join(self.root, "autonomy.json"), "w", encoding="utf-8") as handle:
            json.dump(POLICY, handle)
        self.ticket = os.path.join(self.root, "proposals", "HG-20260907-01.ticket.json")
        with open(self.ticket, "w", encoding="utf-8") as handle:
            json.dump(TICKET, handle)
        self.env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        shutil.rmtree(self.root, ignore_errors=True)

    def test_refuses_without_approval_before_touching_network_or_key(self):
        os.environ["HYPERLIQUID_NETWORK"] = "testnet"
        os.environ["HYPERLIQUID_ACCOUNT_ADDRESS"] = ACCOUNT
        os.environ["HYPERLIQUID_PRIVATE_KEY"] = "0x" + "11" * 32
        err = io.StringIO()
        with redirect_stderr(err):
            code = desk_send.main(["--desk-root", self.root, "--ticket", self.ticket])
        self.assertEqual(code, 1)
        self.assertIn("no approval file", err.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.root, "autonomy", "sends.jsonl")))


if __name__ == "__main__":
    unittest.main(verbosity=1)
