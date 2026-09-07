---
description: Halt autonomous sending now. New risk is blocked until the user resumes from their own terminal; reduce-only closes and protective stops still pass.
argument-hint: <reason> [--desk-root path]
---

Halt the HyperGrok autonomous desk. Run `python3 /workspace/hypergrok/scripts/kill_switch.py halt --desk-root <root> --reason "$ARGUMENTS" --by user` (root defaults to `/workspace/trading-desk`), then run `/hypergrok:desk-status` and tell the user what is still open, which positions are protected, and that only they can resume with `python3 /workspace/hypergrok/scripts/kill_switch.py resume --desk-root <root> --by <their name>`. Do not close positions, cancel orders or send anything as part of halting; if the user wants to go flat, that is a reduce-only ticket through the lifecycle, and the policy gate still passes those while halted.
