# HyperGrok autonomous desk

This folder is the desk's working root (`/workspace/trading-desk`). The plugin that runs it is installed from `swcstudiospace/hypergrok-autonomous-desk` and checked out at `/workspace/hypergrok`.

- The desk runs without a human approving trades. The gate is `scripts/policy_gate.py` against `autonomy.json`; the only sender is `scripts/desk_send.py`; the hook in `/workspace/hypergrok/hooks/guard.py` refuses any other write path.
- `autonomy.json`, `risk-limits.md`, `autonomy/gate.key` and `autonomy/HALT` belong to the user. Read them; never write them. Halting is allowed (`kill_switch.py halt`); resuming is not.
- Run one cycle with `/hypergrok:desk-cycle .` and follow `desk-autonomous-loop`. When `autonomy/engine-heartbeat.json` shows the strategy engine trading, the cycle supervises it (`desk-strategy-engine` section 6) and writes no tickets of its own. Never send outside a cycle's ticket.
- `strategies/hg-systematic/RULES.md` (`status:`) and `params.json` belong to the user. Read them; never write them.
- Every number carries a source and a UTC time. A failed read is `unavailable`, never a pass.
- Nothing here deposits, withdraws, bridges, transfers, or touches vaults, sub-accounts or builder fees.
