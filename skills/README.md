# Skills

Twenty-four skills in the portable `SKILL.md` format (`name` and `description` frontmatter, body under 320 lines). Grok Bot reads them from `/workspace/hypergrok/skills/<name>/SKILL.md` and saves each as a shared skill; Claude Code, Grok Build and Cursor load the directory as a plugin. Seventeen are upstream's; the seven autonomy skills are the fork's.

## Bootstrap

| Skill | What it teaches | Primary users |
| --- | --- | --- |
| [hypergrok-bootstrap](hypergrok-bootstrap/SKILL.md) | Pinned install, zero-key Opening Bell, team creation, desk doctor and evidence receipt; read-only, autonomy left off | Desk Lead |

## Hyperliquid skills (how to work with the exchange)

| Skill | What it teaches | Writes to the exchange? | Primary users |
| --- | --- | --- | --- |
| [hyperliquid-setup](hyperliquid-setup/SKILL.md) | Networks, SDK install, connectivity check, API wallet provisioning through the secure secret store, readiness check, rotation | no | Desk Lead, Execution Trader |
| [hyperliquid-market-data](hyperliquid-market-data/SKILL.md) | Prices, book depth, funding, OI, volume, candles, spot and HIP-3 metadata, dataset saving | no | Market Analyst, Strategist, Risk Manager |
| [hyperliquid-account](hyperliquid-account/SKILL.md) | Positions, margin, balances, open orders with trigger detail, fills, funding paid, ledger, order status, portfolio, fees, rate limit | no | Risk Manager, Execution Trader, Trade Reviewer |
| [hyperliquid-orders](hyperliquid-orders/SKILL.md) | Limit, IOC, TP/SL with grouping, cloid, cancel, modify, rounding, response statuses, error strings | **yes** (through `desk_send.py`) | Execution Trader |
| [hyperliquid-positions](hyperliquid-positions/SKILL.md) | Leverage and margin mode, isolated margin, margin tiers, liquidation, closing, protection checks | **yes** (leverage, closes) | Execution Trader, Risk Manager (reads) |
| [hyperliquid-websocket](hyperliquid-websocket/SKILL.md) | Live subscriptions, watch processes, heartbeat and supervision | no | Market Analyst, Execution Trader, Strategist |
| [hyperliquid-advanced](hyperliquid-advanced/SKILL.md) | Dead-man's switch, TWAP, spot orders, expiresAfter, agent approval from code, sub-accounts, HIP-3, what the desk does not do | **yes** (some) | Execution Trader |
| [hyperliquid-api-reference](hyperliquid-api-reference/SKILL.md) | Every request type and action, statuses, asset ids, tick/lot, rate limits, WS types, error strings, docs links | no | everyone |

## Desk skills (how the team works)

| Skill | What it covers | Primary users |
| --- | --- | --- |
| [desk-operating-model](desk-operating-model/SKILL.md) | Roles, seats, workspace, the four engagement levels, evidence standard, the gate in place of approval, handoff format | everyone |
| [desk-trade-lifecycle](desk-trade-lifecycle/SKILL.md) | The seven stages of a trade, the proposal file, the ticket in markdown and JSON, the policy gate stage, definitions of done | Desk Lead, everyone |
| [desk-risk-limits](desk-risk-limits/SKILL.md) | The limits file, sizing arithmetic, margin tiers, book check, veto rules, agreement with `autonomy.json` | Risk Manager |
| [desk-execution-protocol](desk-execution-protocol/SKILL.md) | Pre-send checklist, the single send through `desk_send.py`, the maker-first sequence inside one send, unknown results, reconciliation, rehearsal rule | Execution Trader |
| [desk-monitoring](desk-monitoring/SKILL.md) | Routines, the desk brief, watches and alert conditions, watching an unattended desk | Desk Lead, Risk Manager, Market Analyst |
| [desk-post-trade-review](desk-post-trade-review/SKILL.md) | Journal format, the cycle block, trade review, weekly review, incident review | Trade Reviewer |
| [desk-incident-response](desk-incident-response/SKILL.md) | Playbooks for unknown sends, mismatches, unprotected positions, outages, key compromise, and when to halt | Execution Trader, Risk Manager, Desk Lead |
| [desk-strategy-lab](desk-strategy-lab/SKILL.md) | Rules first, honest backtests, sanity checks, paper trading on testnet; the output is a strategy folder that goes through `strategy_review.py` before the engine runs it | Strategist |

## Autonomy skills (how the desk trades without you)

| Skill | What it covers | Primary users |
| --- | --- | --- |
| [desk-autonomy-policy](desk-autonomy-policy/SKILL.md) | The `autonomy.json` schema and ceilings, the JSON ticket, what `policy_gate.py` checks and the approval it signs, the sender, the kill switch, who may change what, and what the gate does not protect against | Risk Manager, Execution Trader, Desk Lead, the user |
| [desk-autonomous-loop](desk-autonomous-loop/SKILL.md) | One bounded cycle from pre-flight to journal, cycle rules, running it headlessly in Claude Code or as a Grok Bot routine, watching an unattended desk | Desk Lead, everyone |
| [desk-claude-code-runtime](desk-claude-code-runtime/SKILL.md) | Plugin layout, the settings template, why nothing prompts, the guard hook and what it denies, slash commands, headless invocation and scheduling, verifying a quiet setup | Desk Lead, the user |
| [desk-strategy-engine](desk-strategy-engine/SKILL.md) | The systematic engine: what "high frequency" means here, the five-factor model and universe, running it and its status switch, the risk ladder, the thin-book deferral and real fees, the files it owns, the backtester on 1h, 4h and daily bars and its honest record, how each role supervises it | Desk Lead, Strategist, Risk Manager, Trade Reviewer, the user |
| [desk-strategy-research](desk-strategy-research/SKILL.md) | How the agents author their own strategies: the folder contract (RULES.md, params.json, review.json), the parameter space, the daily research loop, the deterministic gate (`strategy_review.py` and `strategy-criteria.json`), the promotion ladder draft to paper to live (with the paper record before live) and who may move each rung, the weekly re-review and demotion, the long-history and wide-universe checks, the correlation report and the shipped draft folders, budgets and anti-overfitting rules | Strategist, Trade Reviewer, the user |
| [desk-multi-runtime](desk-multi-runtime/SKILL.md) | The four runtimes (Grok Bot, Grok Build, Claude Cowork, Claude Code): who hosts the engine, who supervises, scheduling without prompts, each runtime's guard, hosting the engine anywhere, the pre-flight before switching on | Desk Lead, the user |
| [desk-operations](desk-operations/SKILL.md) | Running the desk as a service: where the key comes from (`engine/secrets.py`, secrets-manager recipes), maker-first execution and what it saves, real fees and the execution-stats controller, the paper-record gate before live, the weekly re-review with automatic demotion, correlation before a share is raised, the risk ladder and the depth check, the read-only dashboard, alerts and metrics, the operator checklist | Desk Lead, Execution Trader, the user |

## Conventions

- Frontmatter: `name` (matches the directory), `description` (what and when, under 1024 characters), `license`, `metadata` (`version`, `author`, `category`, and `network-default` for Hyperliquid skills).
- Bodies: purpose, concepts, copy-pasteable commands (`curl` for reads, Python SDK first and TypeScript second for writes), procedure, pitfalls. No strategy content, no return claims, no emoji.
- Every write path says who may use it and under what approval. Every read says which address to use.
- Snippets are self-contained: each includes its own environment and key loading so a Bot can copy one block and run it.
