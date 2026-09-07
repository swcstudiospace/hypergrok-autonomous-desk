# Provenance

## The fork

HyperGrok Autonomous Desk was forked by SWC Studio on 2026-09-07 from [galleonlabs/hypergrok-trading-desk](https://github.com/galleonlabs/hypergrok-trading-desk) at upstream release 1.4.2, commit `a80d82c`, under the MIT licence. The seven roles, the seventeen original skills, the desk vocabulary, the worked example, the Opening Bell, the desk doctor, the template contract and the release checks are upstream's work and are retained with their notices; see [ATTRIBUTION.md](../ATTRIBUTION.md).

The fork's additions are original prose and standard-library Python written by SWC Studio:

| File | What it is |
| --- | --- |
| `scripts/policy_gate.py`, `scripts/test_policy_gate.py` | the deterministic gate that replaces approval by ticket id, and its tests |
| `scripts/desk_send.py` | the one script that signs an `/exchange` action, on a gate approval |
| `scripts/kill_switch.py` | halt, status and resume |
| `scripts/autonomy_cycle.py` | the headless Claude Code cycle runner: lock, heartbeat, logs, timeout |
| `hooks/hooks.json`, `hooks/guard.py`, `scripts/test_guard.py` | the Claude Code `PreToolUse` guard and its tests |
| `commands/desk-cycle.md`, `commands/desk-status.md`, `commands/desk-halt.md` | the slash commands |
| `template/autonomy.json`, `template/claude/settings.json`, `template/claude/CLAUDE.md` | the policy template and the Claude Code desk-root templates |
| `skills/desk-autonomy-policy`, `skills/desk-autonomous-loop`, `skills/desk-claude-code-runtime` | the three autonomy skills |
| `engine/` (`universe.py`, `data.py`, `signals.py`, `portfolio.py`, `backtest.py`), `scripts/strategy_engine.py`, `scripts/test_engine.py` | the systematic strategy engine, its loop and its tests (the 2.1 release) |
| `scripts/engine_backtest.py`, `template/strategies/hg-systematic/` (`RULES.md`, `params.json`, `BACKTEST.md`, `backtest-2026-09-07.json`) | the backtester, the shipped strategy and its record (the 2.1 release) |
| `deploy/` (`hypergrok-engine.service`, `Dockerfile`, `docker-compose.yml`, `engine.env.example`, `supervisor-cron.example`) | hosting the engine and scheduling the supervising cycle (the 2.1 release) |
| `skills/desk-strategy-engine`, `skills/desk-multi-runtime` | the engine and runtime skills (the 2.1 release) |
| `scripts/strategy_review.py`, `template/strategy-criteria.json`, `engine/strategies.py` | the strategy gate, its written criteria and the multi-strategy registry (the 2.2 release) |
| `engine/alerts.py` | the alert webhook, `alerts.jsonl` and the Prometheus text file (the 2.2 release) |
| `commands/strategy-review.md`, `skills/desk-strategy-research` | the review command and the research-loop skill (the 2.2 release) |
| `scripts/paper_record.py`, `commands/paper-record.md` | the paper-record gate between paper and live, and its command (the 2.3 release) |
| `scripts/strategy_rereview.py` | the weekly walk-forward re-review with one-rung demotion (the 2.3 release) |
| `scripts/desk_dashboard.py` | the read-only dashboard renderer and its localhost file server (the 2.3 release) |
| `engine/secrets.py` | the API wallet key resolver: environment, secrets-manager command, mode-600 file (the 2.3 release) |
| `scripts/test_maker_first.py`, `scripts/test_operations.py` | tests for the maker-first sender path and for the secrets resolver, the re-review and the dashboard (the 2.3 release) |
| `skills/desk-operations` | the operations skill: key, maker-first, paper record, re-review, dashboard, alerts, checklist (the 2.3 release) |
| `engine/risk.py` | the drawdown risk ladder shared by the gate, the engine and the backtester (the 2.4 release) |
| `scripts/execution_stats.py`, `scripts/strategy_correlation.py` | the per-market fill-rate controller and the strategy correlation report (the 2.4 release) |
| `template/strategies/hg-carry/`, `template/strategies/hg-breakout/` (`RULES.md`, `params.json`, `BACKTEST.md`) | two draft strategies with no recorded review (the 2.4 release) |

Upstream files that changed behaviour in the fork (the approval stage, idea origination, the standing-approval rules, the runtime docs) are listed in `CHANGELOG.md` under the fork's first release; the engine, the backtest and the runtimes under the 2.1 heading; the strategy gate, the multi-strategy engine and the alerts under the 2.2 heading; the paper-record gate, maker-first execution, the re-review, the dashboard and the key resolver under the 2.3 heading; real fees, the execution controller, the new factors and draft strategies, the risk ladder, the depth check and the long-history validation under the 2.4 heading. Upstream history is kept there under its own heading.

The backtest record in `template/strategies/hg-systematic/BACKTEST.md` and `backtest-2026-09-07.json` was produced on 2026-09-07 from Hyperliquid's public `/info` endpoint: `candleSnapshot` (hourly mainnet candles) and `fundingHistory` (hourly funding) for the coins named in the record, with `metaAndAssetCtxs` for the liquidity ranking. No private data, no key and no third-party dataset were used, and the engine's candle cache under `<desk-root>/data/` is rebuilt from the same public source. The 2.2 release's review of `hg-systematic` (`scripts/strategy_review.py` against the default criteria: eligible; worst perturbation -4.85% with an -18.6% drawdown; 83% of perturbations positive) was run the same day from the same endpoint. The 2.4 release's 4-hour, 833-day run of the same strategy (`engine_backtest.py --bar-hours 4`; +13.47%, Sharpe 0.83, maxDD -7.06%) used `candleSnapshot` at the `4h` interval from the same public endpoint, and `data/oi-<network>.jsonl` is built from `metaAndAssetCtxs` open interest on each universe refresh.

## Upstream sources

Everything upstream is original prose and original snippets, written against public documentation and open-source SDK code and verified against the live API on 2026-08-16. The fork's scripts were written against the same Hyperliquid documentation and SDK versions, and the Claude Code plugin, hook and headless-mode documentation, and verified on 2026-09-07.

| Source | Used for | Licence |
| --- | --- | --- |
| [Hyperliquid docs](https://hyperliquid.gitbook.io/hyperliquid-docs) | every endpoint, action, field, limit and error string in the `hyperliquid-*` skills, the gate's account reads, the sender's order shapes, and the engine's `candleSnapshot`, `fundingHistory` and `metaAndAssetCtxs` reads | public docs |
| Hyperliquid public `/info` history (`candleSnapshot`, `fundingHistory`), mainnet, 2026-02-10 to 2026-09-07 | the backtest data behind `template/strategies/hg-systematic/BACKTEST.md`; public, unauthenticated, reproducible with `scripts/engine_backtest.py` | public API |
| [hyperliquid-python-sdk](https://github.com/hyperliquid-dex/hyperliquid-python-sdk) 0.24.0 | Python calls in the skills; the SDK the desk installs and `desk_send.py` signs with | MIT |
| [@nktkas/hyperliquid](https://github.com/nktkas/hyperliquid) 0.33.3 | TypeScript calls and formatting helpers | MIT |
| [Grok Bot docs](https://docs.x.ai/grok-bot), [Cursor help](https://cursor.com/help/grok-bot) | Bots, group chats, shared computer, skills, routines, approvals, secrets | public docs |
| [Grok Build skills and plugins](https://docs.x.ai/build/features/skills-plugins-marketplaces), [Agent Skills spec](https://agentskills.io) | plugin layout and `SKILL.md` conventions | public docs |
| [Claude Code docs](https://docs.claude.com/en/docs/claude-code) | plugin manifests and marketplaces, slash commands, `PreToolUse` hooks and `permissionDecision`, permission modes and allow/deny rules, headless `claude -p`; Cowork scheduled tasks and linked computers for `desk-multi-runtime` | public docs |
| [Senpi skills](https://github.com/Senpi-ai/senpi-skills), [cezar-r/hyperliquid-skills](https://github.com/cezar-r/hyperliquid-skills), [Hermes hyperliquid skill](https://github.com/NousResearch/hermes-agent/tree/main/optional-skills/blockchain/hyperliquid) | structure survey only; nothing reused | MIT / Apache-2.0 declarations |
| kaileycompact51/HyperLiquid-Claw | reviewed and not used; it distributes an unverified Windows binary and an obfuscated install script | claimed MIT |
