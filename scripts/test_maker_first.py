#!/usr/bin/env python3
"""Offline tests for maker-first execution with taker fallback. Fake exchange and info; no network, no key."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import desk_send  # noqa: E402
from test_policy_gate import TICKET  # noqa: E402

MAKER = dict(TICKET, execution={"style": "maker-first", "maker_offset_bps": 2.0, "maker_wait_s": 1})


class FakeCloid:
    def __init__(self, raw):
        self.raw = raw

    @classmethod
    def from_str(cls, raw):
        return cls(raw)

    def to_raw(self):
        return self.raw


class FakeInfo:
    def __init__(self, mids, fills_by_cloid):
        self.mids = mids
        self.fills = fills_by_cloid

    def all_mids(self):
        return self.mids

    def query_order_by_cloid(self, account, cloid):
        filled, orig, status = self.fills.get(cloid.raw, (0.0, 0.0, "open"))
        return {"status": "order", "order": {"status": status, "order": {"origSz": str(orig), "sz": str(orig - filled)}}}


class FakeExchange:
    def __init__(self):
        self.actions = []

    def bulk_orders(self, orders, grouping="na"):
        self.actions.append(("bulk", grouping, [dict(o, cloid=o["cloid"].raw) for o in orders]))
        return {"status": "ok", "response": {"type": "order", "data": {"statuses": [{"resting": {"oid": len(self.actions)}}] * len(orders)}}}

    def cancel_by_cloid(self, coin, cloid):
        self.actions.append(("cancel", coin, cloid.raw))
        return {"status": "ok"}

    def set_expires_after(self, ms):
        self.actions.append(("expires", ms))


class MakerFirstCase(unittest.TestCase):
    def setUp(self):
        desk_send.Cloid = FakeCloid
        desk_send.MAKER_POLL_S = 0.01

    def test_build_orders_posts_alo_inside_the_mid(self):
        orders, grouping = desk_send.build_orders(MAKER, 4, 3000.0)
        self.assertEqual(grouping, "normalTpsl")
        self.assertEqual(orders[0]["order_type"], {"limit": {"tif": "Alo"}})
        self.assertLess(orders[0]["limit_px"], 3000.0)
        self.assertAlmostEqual(orders[0]["limit_px"], 2999.4, places=1)
        taker, _ = desk_send.build_orders(TICKET, 4, 3000.0)
        self.assertEqual(taker[0]["order_type"], {"limit": {"tif": "Gtc"}})

    def test_execution_plan_defaults_and_clamps(self):
        self.assertEqual(desk_send.execution_plan(TICKET)["style"], "taker")
        plan = desk_send.execution_plan(dict(TICKET, execution={"style": "maker-first", "maker_wait_s": 9999}))
        self.assertEqual(plan["maker_wait_s"], 300)
        self.assertEqual(desk_send.execution_plan(dict(TICKET, execution={"style": "weird"}))["style"], "taker")

    def run_flow(self, fills):
        orders, _ = desk_send.build_orders(MAKER, 4, 3000.0)
        entry_cloid = orders[0]["cloid"]
        info = FakeInfo({"ETH": 3000.5}, {entry_cloid: fills})
        exchange = FakeExchange()
        log: list = []
        plan = desk_send.execution_plan(MAKER)
        response, cloids = desk_send.maker_first(exchange, info, TICKET["account"], "ETH", MAKER, orders, 4, plan, log)
        return exchange, log, cloids, orders

    def test_full_maker_fill_needs_no_fallback(self):
        exchange, log, cloids, orders = self.run_flow((0.4827, 0.4827, "filled"))
        self.assertEqual([step["step"] for step in log], ["maker-post", "maker-wait"])
        self.assertEqual(len([a for a in exchange.actions if a[0] == "bulk"]), 1)
        self.assertEqual(cloids, [o["cloid"] for o in orders])

    def test_no_fill_cancels_and_falls_back_to_bounded_ioc(self):
        exchange, log, cloids, orders = self.run_flow((0.0, 0.4827, "open"))
        steps = [step["step"] for step in log]
        self.assertEqual(steps, ["maker-post", "maker-wait", "maker-cancel", "taker-fallback"])
        fallback = log[-1]["orders"]
        self.assertEqual(fallback[0]["order_type"], {"limit": {"tif": "Ioc"}})
        self.assertGreaterEqual(fallback[0]["limit_px"], 3000.5)
        self.assertEqual(fallback[0]["sz"], 0.4827)
        self.assertEqual(fallback[1]["order_type"]["trigger"]["tpsl"], "sl")
        self.assertEqual(len(cloids), 4)

    def test_partial_fill_is_protected_before_the_fallback(self):
        exchange, log, cloids, orders = self.run_flow((0.2, 0.4827, "open"))
        steps = [step["step"] for step in log]
        self.assertEqual(steps, ["maker-post", "maker-wait", "maker-cancel", "protect-partial", "taker-fallback"])
        protect = log[3]["order"]
        self.assertEqual(protect["sz"], 0.2)
        self.assertTrue(protect["reduce_only"])
        self.assertEqual(protect["order_type"]["trigger"]["tpsl"], "sl")
        self.assertAlmostEqual(log[4]["orders"][0]["sz"], 0.2827, places=4)

    def test_fallback_refuses_when_price_moved_past_tolerance(self):
        orders, _ = desk_send.build_orders(MAKER, 4, 3000.0)
        info = FakeInfo({"ETH": 3020.0}, {orders[0]["cloid"]: (0.0, 0.4827, "open")})
        exchange = FakeExchange()
        log: list = []
        desk_send.maker_first(exchange, info, TICKET["account"], "ETH", MAKER, orders, 4, desk_send.execution_plan(MAKER), log)
        self.assertEqual(log[-1]["step"], "taker-skipped")
        self.assertEqual(len([a for a in exchange.actions if a[0] == "bulk"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
