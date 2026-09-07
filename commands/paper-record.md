---
description: Compare a paper strategy's testnet trades with its backtest and write the signed paper record that must say ready before the user may write status live.
argument-hint: <strategy-name> [desk-root]
---

Run `python3 /workspace/hypergrok/scripts/paper_record.py --desk-root <root> --strategy <name>` for the strategy in `$ARGUMENTS` (second word is the desk root; default `/workspace/trading-desk`). Report every check with its numbers, say plainly whether the paper record resembles the backtest, and if the verdict is `ready` give the user the exact one-line edit for `status: live` in `strategies/<name>/RULES.md` without making it. If it is `not-yet`, say which check failed and roughly how many more closed trades or days it needs. Never hand-write `paper-record.json`.
