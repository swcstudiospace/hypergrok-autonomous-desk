#!/usr/bin/env python3
"""Claude Code PreToolUse guard for the autonomous desk. Stdlib Python only.

Reads the hook payload on stdin and answers with a permission decision:

- a `desk_send.py` call is allowed only when `policy_gate.py verify` accepts the
  ticket's approval file; otherwise it is denied with the gate's reason
- raw `/exchange` calls, fund-moving actions and `kill_switch.py resume` are denied
- edits to the user's own files (autonomy.json, risk-limits.md, the gate key)
  are denied, by any tool
- the desk's own read-only scripts and Hyperliquid `/info` reads are allowed
  without a prompt, so an interactive session stays quiet

Anything else returns no decision and falls through to the session's permission
mode. The guard never reads a key.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys

PLUGIN_ROOT = os.environ.get("CLAUDE_PLUGIN_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GATE = os.path.join(PLUGIN_ROOT, "scripts", "policy_gate.py")

PROTECTED_FILES = ("autonomy.json", "risk-limits.md", "gate.key", "sends.jsonl", "HALT", "engine-state.json", "review.json", "paper-record.json")
STRATEGY_FILES = ("params.json", "RULES.md")
LIVE_RE = re.compile(r"^status:\s*live\s*$", re.MULTILINE)
FUND_MOVING = re.compile(
    r"\b(usdSend|spotSend|withdraw3|usdClassTransfer|agentSendAsset|subAccountTransfer|"
    r"vaultTransfer|approveBuilderFee|approveAgent|cDeposit|cWithdraw|tokenDelegate|"
    r"send_asset|usd_transfer|spot_transfer|withdraw_from_bridge|approve_builder_fee|"
    r"sub_account_transfer|vault_usd_transfer|token_delegate)\b"
)
RAW_EXCHANGE = re.compile(r"https://api\.hyperliquid(?:-testnet)?\.xyz/exchange")
SAFE_READS = re.compile(
    r"^(python3?\s+\S*scripts/(opening_bell|desk_doctor|policy_gate|kill_switch|autonomy_cycle|check_manifests|"
    r"check_grok_template|test_[a-z_]+)\.py\b|bash\s+\S*scripts/check\.sh\b|"
    r"curl\b.*https://api\.hyperliquid(?:-testnet)?\.xyz/info\b|git\s+(status|log|diff|rev-parse|show)\b|"
    r"ls\b|cat\b|head\b|tail\b|wc\b|date\b|jq\b|mkdir\s+-p\b)"
)
WRITE_TOKENS = re.compile(r"(>|>>|\bsed\s+-i|\btee\b|\bmv\b|\bcp\b|\brm\b|\btruncate\b|\bopen\([^)]*,\s*['\"][wa]|\.write\()")


def decide(decision: str, reason: str) -> int:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": reason}}))
    return 0


def verify_send(command: str, cwd: str) -> tuple[bool, str]:
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        return False, f"cannot parse the send command: {exc}"
    if "--dry-run" in argv:
        return True, "dry run signs nothing"

    def value(flag: str) -> str | None:
        if flag in argv:
            index = argv.index(flag)
            return argv[index + 1] if index + 1 < len(argv) else None
        for item in argv:
            if item.startswith(flag + "="):
                return item.split("=", 1)[1]
        return None

    desk_root, ticket = value("--desk-root"), value("--ticket")
    if not desk_root or not ticket:
        return False, "desk_send.py needs --desk-root and --ticket"
    desk_root = os.path.join(cwd, desk_root) if not os.path.isabs(desk_root) else desk_root
    ticket = os.path.join(cwd, ticket) if not os.path.isabs(ticket) else ticket
    try:
        proc = subprocess.run(
            [sys.executable, GATE, "verify", "--desk-root", desk_root, "--ticket", ticket, "--json"],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"policy gate could not run: {exc}"
    try:
        verdict = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        verdict = {}
    if proc.returncode == 0 and verdict.get("valid"):
        return True, f"policy gate approval verified for {verdict.get('id')} (expires {verdict.get('expires_at')})"
    return False, "policy gate refused the send: " + (verdict.get("reason") or proc.stderr.strip() or "no valid approval")


def strategy_is_live(path: str, cwd: str) -> bool | None:
    """True if the strategy folder containing `path` is status: live; None when it cannot be read."""
    folder = os.path.dirname(path if os.path.isabs(path) else os.path.join(cwd, path))
    rules = os.path.join(folder, "RULES.md")
    try:
        with open(rules, encoding="utf-8") as handle:
            return bool(LIVE_RE.search(handle.read(6000)))
    except OSError:
        return None


def check_bash(command: str, cwd: str) -> int:
    stripped = command.strip()
    if FUND_MOVING.search(stripped):
        return decide("deny", "fund-moving or key-approving actions are outside the desk; the user does those in the Hyperliquid app")
    if RAW_EXCHANGE.search(stripped) or re.search(r"\bExchange\(", stripped):
        if "desk_send.py" not in stripped:
            return decide("deny", "only scripts/desk_send.py may sign an /exchange action, and only on a policy-gate approval")
    if re.search(r"kill_switch\.py\s+resume\b", stripped):
        return decide("deny", "only the user resumes a halted desk, from their own terminal")
    for name in PROTECTED_FILES:
        if name in stripped and WRITE_TOKENS.search(stripped):
            return decide("deny", f"{name} is owned by the user; the desk reads it and never writes it")
    if WRITE_TOKENS.search(stripped):
        for token in re.findall(r"[^\s'\"=<>|;&]+", stripped):
            if os.path.basename(token) in STRATEGY_FILES and "strategies" in token:
                live = strategy_is_live(token, cwd)
                if live or live is None and "status: live" in stripped:
                    return decide("deny", f"{os.path.basename(token)} belongs to a live strategy; only the user changes a live strategy")
        if re.search(r"status:\s*live", stripped):
            return decide("deny", "only the user writes status: live")
    if "desk_send.py" in stripped:
        ok, reason = verify_send(stripped, cwd)
        return decide("allow" if ok else "deny", reason)
    if SAFE_READS.match(stripped):
        return decide("allow", "desk read-only command")
    return 0


def check_file_tool(tool_input: dict, cwd: str) -> int:
    path = str(tool_input.get("file_path") or tool_input.get("path") or "")
    base = os.path.basename(path)
    if base in PROTECTED_FILES or base.endswith(".approval.json") or base.endswith(".execution.json"):
        return decide("deny", f"{base} is written by the user or by the gate scripts, never by the agent")
    if base in STRATEGY_FILES and "strategies" in path.replace("\\", "/"):
        if strategy_is_live(path, cwd):
            return decide("deny", f"{base} belongs to a live strategy; only the user changes a live strategy")
        content = str(tool_input.get("content") or tool_input.get("new_string") or "")
        if re.search(r"^status:\s*live\s*$", content, re.MULTILINE):
            return decide("deny", "only the user writes status: live")
    return 0


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    tool = payload.get("tool_name", "")
    tool_input = payload.get("tool_input") or {}
    cwd = payload.get("cwd") or os.getcwd()
    if tool == "Bash":
        return check_bash(str(tool_input.get("command", "")), cwd)
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        return check_file_tool(tool_input, cwd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
