---
description: Review a strategy folder against the written criteria on real Hyperliquid history and sign the result. Arguments - strategy name, optional desk root.
argument-hint: <strategy-name> [desk-root]
---

Review the strategy named in `$ARGUMENTS` (second word, if present, is the desk root; default `/workspace/trading-desk`) following `desk-strategy-research`.

1. Read `strategies/<name>/RULES.md` and `params.json`. Confirm the hypothesis section exists and that no parameter was chosen from a prior backtest of the same data; if the folder has no hypothesis, stop and write one with the user before reviewing.
2. Run `python3 /workspace/hypergrok/scripts/strategy_review.py --desk-root <root> --strategy <name>` (add `--offline` only if the exchange is unreachable and cached history exists). Paste the whole output into `strategies/<name>/BACKTEST.md` under a dated heading.
3. Report the verdict, every failed check, the worst perturbation row, and whether the perturbation rows look like one strategy or a lucky corner. Do not describe an eligible verdict as a forecast.
4. If eligible and the policy mode is testnet, you may set `status: paper` in `RULES.md` and note it in today's journal. Never write `status: live`; if the user wants that, give them the exact one-line edit and stop.
