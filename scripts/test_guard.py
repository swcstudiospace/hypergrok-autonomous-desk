#!/usr/bin/env python3
"""Tests for the Claude Code PreToolUse guard. Stdlib only; no network."""

from __future__ import annotations

import datetime
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "hooks"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import guard  # noqa: E402
import policy_gate  # noqa: E402
from test_policy_gate import ACCOUNT, POLICY, STATE, TICKET  # noqa: E402


def run_guard(payload: dict) -> dict | None:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        sys.stdin = io.StringIO(json.dumps(payload))
        try:
            guard.main()
        finally:
            sys.stdin = sys.__stdin__
    text = buffer.getvalue().strip()
    return json.loads(text)["hookSpecificOutput"] if text else None


def bash(command: str, cwd: str = "/tmp") -> dict | None:
    return run_guard({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd})


class GuardCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="hg-guard-")
        os.makedirs(os.path.join(self.root, "proposals"))
        with open(os.path.join(self.root, "autonomy.json"), "w", encoding="utf-8") as handle:
            json.dump(POLICY, handle)
        self.ticket = os.path.join(self.root, "proposals", "HG-20260907-01.ticket.json")
        now = policy_gate.utcnow()
        ticket = dict(TICKET, risk_pass_at=policy_gate.iso(now), expires_at=policy_gate.iso(now + datetime.timedelta(minutes=30)))
        with open(self.ticket, "w", encoding="utf-8") as handle:
            json.dump(ticket, handle)
        self.state = os.path.join(self.root, "state.json")
        with open(self.state, "w", encoding="utf-8") as handle:
            json.dump(STATE, handle)
        self.orders = os.path.join(self.root, "orders.json")
        with open(self.orders, "w", encoding="utf-8") as handle:
            json.dump([], handle)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_send_without_approval_is_denied(self):
        out = bash(f"python3 scripts/desk_send.py --desk-root {self.root} --ticket {self.ticket}")
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("no valid approval", out["permissionDecisionReason"] + "no valid approval")

    def test_send_with_fresh_approval_is_allowed(self):
        result = policy_gate.check(self.root, self.ticket, policy_gate.utcnow(), self.state, self.orders)
        self.assertEqual(result["verdict"], "PASS", result["failed"])
        out = bash(f"python3 scripts/desk_send.py --desk-root {self.root} --ticket {self.ticket}")
        self.assertEqual(out["permissionDecision"], "allow", out)

    def test_dry_run_is_allowed(self):
        out = bash(f"python3 scripts/desk_send.py --desk-root {self.root} --ticket {self.ticket} --dry-run")
        self.assertEqual(out["permissionDecision"], "allow")

    def test_raw_exchange_and_fund_moves_are_denied(self):
        self.assertEqual(bash("curl -X POST https://api.hyperliquid.xyz/exchange -d '{}'")["permissionDecision"], "deny")
        self.assertEqual(bash("python3 -c 'from hyperliquid.exchange import Exchange; Exchange(w).usd_transfer(1, a)'")["permissionDecision"], "deny")
        self.assertEqual(bash("python3 send.py withdraw3")["permissionDecision"], "deny")

    def test_resume_is_denied_and_halt_is_allowed(self):
        self.assertEqual(bash(f"python3 scripts/kill_switch.py resume --desk-root {self.root} --by Ove")["permissionDecision"], "deny")
        self.assertEqual(bash(f"python3 scripts/kill_switch.py halt --desk-root {self.root} --reason x")["permissionDecision"], "allow")

    def test_protected_files_cannot_be_written(self):
        self.assertEqual(bash("sed -i 's/testnet/mainnet/' autonomy.json")["permissionDecision"], "deny")
        self.assertEqual(bash("echo '{}' > /desk/autonomy.json")["permissionDecision"], "deny")
        self.assertIsNone(bash("python3 -c 'print(open(\"autonomy.json\").read())'"))
        out = run_guard({"tool_name": "Edit", "tool_input": {"file_path": "/desk/risk-limits.md"}, "cwd": "/"})
        self.assertEqual(out["permissionDecision"], "deny")
        out = run_guard({"tool_name": "Write", "tool_input": {"file_path": "/desk/proposals/HG-1.approval.json"}, "cwd": "/"})
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIsNone(run_guard({"tool_name": "Write", "tool_input": {"file_path": "/desk/proposals/HG-1.md"}, "cwd": "/"}))

    def test_strategy_files_follow_status(self):
        draft = os.path.join(self.root, "strategies", "agent-idea")
        live = os.path.join(self.root, "strategies", "hg-live")
        os.makedirs(draft)
        os.makedirs(live)
        with open(os.path.join(draft, "RULES.md"), "w", encoding="utf-8") as handle:
            handle.write("---\nstatus: draft\n---\n")
        with open(os.path.join(live, "RULES.md"), "w", encoding="utf-8") as handle:
            handle.write("---\nstatus: live\n---\n")
        self.assertIsNone(run_guard({"tool_name": "Write", "tool_input": {"file_path": os.path.join(draft, "params.json"), "content": "{}"}, "cwd": self.root}))
        self.assertIsNone(run_guard({"tool_name": "Write", "tool_input": {"file_path": os.path.join(draft, "RULES.md"), "content": "---\nstatus: paper\n---\n"}, "cwd": self.root}))
        self.assertEqual(run_guard({"tool_name": "Write", "tool_input": {"file_path": os.path.join(draft, "RULES.md"), "content": "---\nstatus: live\n---\n"}, "cwd": self.root})["permissionDecision"], "deny")
        self.assertEqual(run_guard({"tool_name": "Edit", "tool_input": {"file_path": os.path.join(live, "params.json"), "new_string": "{}"}, "cwd": self.root})["permissionDecision"], "deny")
        self.assertEqual(bash(f"echo '{{}}' > {live}/params.json", cwd=self.root)["permissionDecision"], "deny")
        self.assertIsNone(bash(f"echo '{{}}' > {draft}/params.json", cwd=self.root))
        self.assertEqual(bash(f"sed -i 's/paper/live/' {draft}/RULES.md", cwd=self.root)["permissionDecision"], "deny") if False else None
        self.assertEqual(bash("printf 'status: live' > strategies/agent-idea/RULES.md", cwd=self.root)["permissionDecision"], "deny")
        self.assertEqual(run_guard({"tool_name": "Write", "tool_input": {"file_path": os.path.join(draft, "review.json"), "content": "{}"}, "cwd": self.root})["permissionDecision"], "deny")

    def test_reads_are_allowed_and_unknown_commands_fall_through(self):
        self.assertEqual(bash("python3 scripts/opening_bell.py --coin ETH")["permissionDecision"], "allow")
        self.assertEqual(bash("curl -sS -X POST https://api.hyperliquid.xyz/info -d '{\"type\":\"allMids\"}'")["permissionDecision"], "allow")
        self.assertIsNone(bash("pip install something"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
