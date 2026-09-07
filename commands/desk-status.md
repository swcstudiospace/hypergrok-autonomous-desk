---
description: Read-only status of the autonomous desk - policy mode, halt state, heartbeat, book, protection, open sends and today's PnL against the loss stop.
argument-hint: [desk-root]
---

Report the state of the HyperGrok autonomous desk at `$ARGUMENTS` (default `/workspace/trading-desk`). Read-only: no ticket, no send, no file edits.

1. `python3 /workspace/hypergrok/scripts/policy_gate.py policy --desk-root <root>` and `python3 /workspace/hypergrok/scripts/kill_switch.py status --desk-root <root>`.
2. `autonomy/heartbeat.json`: last cycle start, finish, exit code and log path. Say if the last cycle is older than twice `cycle_interval_minutes`.
3. Live `clearinghouseState` and `frontendOpenOrders` for the policy account: equity, positions with entry, mark, unrealised PnL, leverage, liquidation distance, and whether each has a resting reduce-only stop. Unprotected positions are reported first.
4. `autonomy/sends.jsonl`: sends in the last hour and 24 hours against the policy limits, and any `in-flight` or `unknown` entry without a reconciled `.execution.json`.
5. Today's start-of-day equity from `autonomy/day-<network>-<date>.json` versus live equity, as a percentage against `daily_loss_stop_pct`.
6. Proposals opened today from `proposals/`, each with its stage and, if gated, the verdict and failed gates.

Present it as the DESK BRIEF block from `desk-monitoring`, facts with sources and UTC times, and finish with the one thing the user should look at first.
