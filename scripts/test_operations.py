#!/usr/bin/env python3
"""Offline tests for the operations layer: secrets resolution, re-review demotion, dashboard render. No network."""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import desk_dashboard  # noqa: E402
import strategy_rereview  # noqa: E402
from engine import secrets, strategies  # noqa: E402
from test_engine import synthetic_bars  # noqa: E402
from test_policy_gate import POLICY  # noqa: E402

KEY = "0x" + "ab" * 32


class SecretsCase(unittest.TestCase):
    def setUp(self):
        self.env = dict(os.environ)
        for name in (secrets.ENV_KEY, secrets.ENV_COMMAND, secrets.ENV_FILE):
            os.environ.pop(name, None)
        self.tmp = tempfile.mkdtemp(prefix="hg-secrets-")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_environment_wins_and_is_validated(self):
        os.environ[secrets.ENV_KEY] = KEY[2:]
        self.assertEqual(secrets.load_key(), KEY)
        self.assertIn("environment", secrets.describe())
        os.environ[secrets.ENV_KEY] = "not-a-key"
        with self.assertRaises(secrets.KeyUnavailable):
            secrets.load_key()

    def test_command_source_runs_without_a_shell(self):
        os.environ[secrets.ENV_COMMAND] = f"{sys.executable} -c \"print('{KEY}')\""
        self.assertEqual(secrets.load_key(), KEY)
        self.assertIn("command", secrets.describe())
        os.environ[secrets.ENV_COMMAND] = f"{sys.executable} -c \"import sys; sys.exit(3)\""
        with self.assertRaises(secrets.KeyUnavailable) as ctx:
            secrets.load_key()
        self.assertIn("exited 3", str(ctx.exception))
        self.assertNotIn(KEY, str(ctx.exception))

    def test_file_source_requires_tight_permissions(self):
        path = os.path.join(self.tmp, "key")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(KEY + "\n")
        os.chmod(path, 0o644)
        os.environ[secrets.ENV_FILE] = path
        with self.assertRaises(secrets.KeyUnavailable) as ctx:
            secrets.load_key()
        self.assertIn("chmod 600", str(ctx.exception))
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        self.assertEqual(secrets.load_key(), KEY)
        self.assertIn("file", secrets.describe())

    def test_recipes_are_plain_commands(self):
        for name, command in secrets.RECIPES.items():
            self.assertNotIn("|", command, name)
            self.assertNotIn("$", command, name)


class RereviewCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="hg-rereview-")
        os.makedirs(os.path.join(self.root, "data"))
        with open(os.path.join(self.root, "autonomy.json"), "w", encoding="utf-8") as handle:
            json.dump(POLICY, handle)
        coins = {name: synthetic_bars(1200, i + 50, drift=d) for i, (name, d) in enumerate([("BTC", 0.0), ("A", 0.0), ("B", 0.0), ("C", 0.0), ("D", 0.0)])}
        for coin, bars in coins.items():
            with open(os.path.join(self.root, "data", f"mainnet-{coin}-1h.json"), "w", encoding="utf-8") as handle:
                json.dump(bars, handle)
        with open(os.path.join(self.root, "data", "mainnet-funding.json"), "w", encoding="utf-8") as handle:
            json.dump({c: [{"t": b["t"], "rate": 0.0000125} for b in bars] for c, bars in coins.items()}, handle)
        self.folder = os.path.join(self.root, "strategies", "churn")
        os.makedirs(self.folder)
        with open(os.path.join(self.folder, "RULES.md"), "w", encoding="utf-8") as handle:
            handle.write("---\nname: churn\nstatus: live\n---\n")
        with open(os.path.join(self.folder, "params.json"), "w", encoding="utf-8") as handle:
            json.dump({"entry_threshold": 0.1, "min_hold_hours": 0, "decision_interval_hours": 1, "min_bars": 150, "stop_atr_multiple": 0.5}, handle)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def status(self) -> str:
        with open(os.path.join(self.folder, "RULES.md"), encoding="utf-8") as handle:
            return strategies.parse_frontmatter(handle.read()).get("status")

    def test_rejected_rereview_demotes_one_rung_and_never_promotes(self):
        code = strategy_rereview.main(["--desk-root", self.root, "--offline", "--dry-run"])
        self.assertEqual(self.status(), "live")
        self.assertEqual(code, 0)
        code = strategy_rereview.main(["--desk-root", self.root, "--offline"])
        self.assertEqual(code, 1)
        self.assertEqual(self.status(), "paper")
        events = [json.loads(line) for line in open(os.path.join(self.root, "autonomy", "events.jsonl"), encoding="utf-8")]
        self.assertEqual(events[-1]["type"], "strategy_demoted")
        self.assertEqual((events[-1]["from"], events[-1]["to"]), ("live", "paper"))
        strategy_rereview.main(["--desk-root", self.root, "--offline"])
        self.assertEqual(self.status(), "draft")
        strategy_rereview.main(["--desk-root", self.root, "--offline"])
        self.assertEqual(self.status(), "draft")


class DashboardCase(unittest.TestCase):
    def test_renders_from_an_empty_desk(self):
        root = tempfile.mkdtemp(prefix="hg-dash-")
        try:
            with open(os.path.join(root, "autonomy.json"), "w", encoding="utf-8") as handle:
                json.dump(POLICY, handle)
            os.makedirs(os.path.join(root, "autonomy"))
            with open(os.path.join(root, "autonomy", "engine-heartbeat.json"), "w", encoding="utf-8") as handle:
                json.dump({"at": "2026-09-07T00:00:00Z", "status": "observing", "equity": 10200.0, "positions": 0, "unprotected": [], "strategies": {}, "plans": {}}, handle)
            for day, eq in (("20260905", 10000.0), ("20260906", 10100.0)):
                with open(os.path.join(root, "autonomy", f"day-testnet-{day}.json"), "w", encoding="utf-8") as handle:
                    json.dump({"date": day, "start_equity_usd": eq}, handle)
            code = desk_dashboard.main(["--desk-root", root])
            self.assertEqual(code, 0)
            page = open(os.path.join(root, "autonomy", "dashboard.html"), encoding="utf-8").read()
            self.assertIn("<title>HyperGrok Desk</title>", page)
            self.assertIn("<path class='series'", page)
            self.assertIn("read-only", page)
            self.assertNotIn("HYPERLIQUID_PRIVATE_KEY", page)
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=1)
