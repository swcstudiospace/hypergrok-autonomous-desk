# How the desk works

HyperGrok runs inside your own runtime: seven Bots on a shared computer in Grok Bot, one Grok Build or Claude Code session playing seven roles against the same files, or a Claude Cowork task supervising a desk on your linked computer. Beside the roles runs a deterministic strategy engine that trades the liquid universe through the same gate. This repository is the blueprint they build from, and the scripts they are not allowed to argue with.

## The floor

```
you  (writes autonomy.json and risk-limits.md once; resumes a halt; otherwise absent)
 |
 v
Trading Floor (group chat, 6 Bots)  or  one Claude Code session, seven labelled passes       DM / journal
  Desk Lead --------------------------------------------------------------------------------> Trade Reviewer
   |     |     |     |     |                                                                   journal, cycle summary, reviews
   |     |     |     |     +-- Execution Trader --> policy_gate.py check --> desk_send.py --> Hyperliquid /exchange
   |     |     |     |                                  |  reads autonomy.json,        |  the one signer, on an
   |     |     |     |                                  |  ceilings, HALT, ledger,     |  approval file, once,
   |     |     |     |                                  |  live account                |  with expiresAfter
   |     |     |     +-------- Risk Manager ------------> Hyperliquid /info       (your account, live; writes the ticket)
   |     |     +-------------- Strategist --------------> Hyperliquid /info       (history, live strategies, discretionary ideas)
   |     +-------------------- Research Analyst --------> browser, public data
   +-------------------------- Market Analyst ----------> Hyperliquid /info, /ws (markets)

service:  strategy_engine.py (engine/, 1-minute risk clock, 4-hour decision clock)
            universe every 15 min --> Hyperliquid /info (liquidity, candles, funding, your account)
            protect / close / entry tickets --> proposals/<id>.ticket.json --> policy_gate.py check --> desk_send.py
            runs every strategies/<name>/ with status paper|live AND a signed, fresh review.json (engine/strategies.py); live also needs a ready paper-record.json
            entry tickets carry execution.style maker-first: desk_send.py posts Alo, waits, cancels, protects any partial, then a bounded IOC; every step in the execution record
            before an entry: l2Book depth within 10 bps >= limits.min_depth_multiple x notional, else deferred and retried for entry_retry_minutes
            risk ladder (engine/risk.py, limits.risk_ladder): drawdown from autonomy/equity-peak-<network>.json scales gross exposure here and the per-trade budget at the gate
            fees: desk_send.py writes autonomy/fees.json from userFees; the engine sizes on it; execution_stats.py writes autonomy/execution-stats.json and the engine applies its recommended offset and wait
            state: autonomy/{engine-state.json, engine-heartbeat.json, engine.log, universe.json, metrics.prom, alerts.jsonl, fees.json, execution-stats.json, equity-peak-<network>.json}, data/oi-<network>.jsonl; the roles read them and supervise

strategy gate:  strategy_review.py --strategy <name> --> backtest on real history --> template/strategy-criteria.json --> strategies/<name>/review.json
                  (signed with gate.key over RULES.md + params.json bytes; editing either voids it; agents run it, never write its output by hand)
                  includes a recent-window criterion, a long-history check (4h bars, about 833 days) and a wide-universe check (top 40); stores the daily curve
                  strategy_rereview.py (weekly cron, yours) reruns it and demotes one rung on rejection: live -> paper -> draft
                  strategy_correlation.py reads the stored curves and prints the correlation between strategies; a pair above 0.7 is one bet (read it before raising a share)

paper-record gate:  paper_record.py --strategy <name> --> testnet realised events vs the review's backtest distribution --> strategies/<name>/paper-record.json
                  (signed over the review's digest; the engine refuses status: live without ready; nobody hand-writes it)

computer:  /workspace/hypergrok (this repo)      /workspace/trading-desk (the desk's files)
state:     autonomy.json (yours; limits now include risk_ladder and min_depth_multiple)  autonomy/{gate.key, HALT, sends.jsonl, events.jsonl, heartbeat.json, day-*.json, equity-peak-<network>.json}
strategy:  strategies/<name>/{RULES.md (status: draft | paper | live; live is yours alone), params.json, review.json (the gate's), paper-record.json (paper_record.py's), BACKTEST.md}
alerts:    HYPERGROK_ALERT_WEBHOOK (Slack, Discord or JSON) on halt, unknown send, repeated unavailable, demotion; autonomy/alerts.jsonl; autonomy/metrics.prom each tick
dashboard: desk_dashboard.py --> autonomy/dashboard.html (self-contained, read-only, refreshes itself every minute; --serve on localhost only)
secret:    engine/secrets.py resolves a trade-only API wallet key: HYPERLIQUID_PRIVATE_KEY, else HYPERGROK_KEY_COMMAND (secrets manager), else a mode-600 file; desk_send.py calls it only to sign and reports the source
guard:     hooks/guard.py (Claude Code PreToolUse) - denies any exchange write that is not desk_send.py on a valid approval
timer:     scripts/autonomy_cycle.py --once (cron), a Desk Lead routine in Grok Bot, grok -p under cron, or a Cowork scheduled task
```

A desk built by `hypergrok-bootstrap` starts on the read plane: it installs the pinned release, runs `scripts/opening_bell.py` against public `/info`, prepares the desk, creates the team when the product allows it, and finishes with `scripts/desk_doctor.py`. None of those first-run paths reads a key or calls `/exchange`, and none of them writes `autonomy.json`. Autonomy is a second step, taken by you.

Grok Bot facts that shaped this: group chats hold up to six Bots, Bots can create other Bots, all your Bots share one computer, skills are shared across Bots, actions can be put behind approval, and secrets go in through a secure secret card. Claude Code facts that shaped the rest: a plugin can ship commands and a `PreToolUse` hook, a hook's deny wins over `bypassPermissions`, and `claude -p` runs a command headlessly with a bounded turn count.

## One trade, seven stages

```
idea -> evidence -> risk sign-off -> policy gate -> one send -> reconciliation -> review
```

The Desk Lead keeps it moving. Analysts bring sourced, timestamped evidence. The Strategist originates the idea, from a live strategy's rules or from its own judgement with a stated invalidation. The Risk Manager sizes from your live account and the exchange's real limits, and writes the ticket twice: markdown for the record and `proposals/<id>.ticket.json` for the gate. `scripts/policy_gate.py` checks that ticket against `autonomy.json`, the desk's ceilings, the halt file, the send ledger and a fresh account read, and on a PASS writes a signed approval next to it. The Execution Trader calls `scripts/desk_send.py` once, which refuses without that approval, records intent before sending, sends with an expiry, and reconciles by client order id. The Trade Reviewer journals the cycle and, when the trade closes, grades process and outcome separately.

Adjusting, adding, reducing and closing are trades too: same path, new ticket under the same id with a suffix, its own gate run, its own approval file.

## The engine

`scripts/strategy_engine.py` and the `engine/` package are the part of the desk that does the same arithmetic every minute for months without an LLM in the loop per trade. Every minute it reads the live book, writes a `protect` ticket for any position without a resting stop, logs positions that vanished as `realised_*` events, and halts the desk after three failed reads or an unknown send. Every fifteen minutes it rebuilds the universe: the top twenty perps by open interest that pass liquidity floors, intersected with the policy's `allowed_markets`, where `["*"]` means the whole engine universe. On each strategy's decision clock (four hours for `hg-systematic`) it scores that strategy's universe subset on the shared factor model (vol-normalised momentum, funding carry, short-horizon reversion, range breakout and open-interest change, with a BTC regime filter) with that strategy's parameters and writes the exits and entries the scores call for, sized on the stressed stop at the account's real taker rate (`autonomy/fees.json`) to the policy's risk per trade, scaled down by the policy's risk ladder when equity is in a drawdown from its peak, bounded by the strategy's `share` of the policy's slots, and deferred when the resting depth within 10 bps is below `min_depth_multiple` times the notional. Each ticket is the same JSON the Risk Manager would write, with `origin: strategist:<name>`; it goes through `policy_gate.py check` and, on a PASS, one `desk_send.py` call. The engine has no other path to the exchange, and while it is trading the roles supervise it (heartbeat, gate blocks, open risk, reconciled sends, a paragraph of interpretation) and write no ticket of their own. A live strategy's `status` line and `params.json` are yours; the backtester, `scripts/engine_backtest.py`, runs the same signal code on real history at 1-hour, 4-hour or daily bars, and its record, `BACKTEST.md`, says plainly that the seven-month result flips sign under a small change of weights and that the 833-day 4-hour run (+13.47%, maxDD -7.06%) is a longer sample of the same one strategy, not a forecast. `desk-strategy-engine` is the full account.

## Agents write strategies

Since the strategy-research release the engine is not tied to the one shipped strategy. A strategy is a folder, `strategies/<name>/`, with `RULES.md` (frontmatter `status`, `share`, optional `allowed_markets`; the hypothesis and rules in prose) and `params.json` (parameters for the same factor engine, so every strategy is that code with different knobs and reviews compare like with like). The Strategist may author such folders. Before the engine will run one, `scripts/strategy_review.py` backtests it on real hourly history with the engine's own code and applies `template/strategy-criteria.json`: minimum trades and days, profit factor, drawdown, fee load, an out-of-sample split, and robustness under perturbation (weights tilted, entry threshold shifted, stop multiple scaled). It writes `review.json` signed with the desk's gate key over the exact bytes of the two files. `engine/strategies.py` then runs only `paper` or `live` folders whose review is eligible, younger than fourteen days, signed with this desk's key and matching the current bytes; editing either file voids the review, a hand-written one fails the signature, and the heartbeat lists every skipped folder with its reason. The ladder is `draft` (anyone; ignored), `paper` (the Strategist may set it after an eligible review; testnet only) and `live` (you alone: the Claude Code guard denies any agent writing that word or editing a live strategy's files, and `review.json`, `paper-record.json` and `strategy-criteria.json` are never agent-written). Two more gates stand around `live`. `scripts/paper_record.py` compares the strategy's realised testnet trades with the review's backtest distribution (trades, days, win rate, average hold, stop rate, drawdown, against the `paper` block of the criteria) and writes `paper-record.json` signed over the review's digest; the engine refuses `status: live` unless that record exists, matches the current review and says `ready`. And the review itself now includes a recent-window criterion (the last thirty days must return no worse than -5%), which `scripts/strategy_rereview.py` reruns weekly from your cron for every paper and live strategy; a rejection demotes the strategy one rung, live to paper or paper to draft, with an event in `autonomy/events.jsonl` and an alert. That script is the only path that moves a status downward on its own, and nothing moves one upward. A pass is a written bar met on one stretch of history and never a forecast: `hg-systematic` passed with a worst perturbation of -4.85% at an -18.6% drawdown and 83% of perturbations positive, which is as much a statement of fragility as of fitness. `desk-strategy-research` has the research loop, the weekly budget and the anti-overfitting rules.

## Where things live

Chat is where the desk talks; files are where it remembers, and on an unattended desk files are the only state that counts.

| File | What it is |
| --- | --- |
| `desk.md` | the desk record: network, account, engagement level, Bots, chats, whether autonomy is on |
| `risk-limits.md` | your sizing limits, versioned; only you change it |
| `autonomy.json` | your standing authority: mode, account, whether the desk may originate, cycle interval, the limits the gate enforces; only you change it |
| `proposals/HG-*.md` | one file per trade idea, appended through its life: evidence, ticket, gate output, send report, reconciliation, review |
| `proposals/HG-*.ticket.json`, `.approval.json`, `.execution.json` | the machine-readable ticket, the gate's signed approval, the sender's record |
| `autonomy/` | the gate key, the halt file, the send ledger, the events log, start-of-day equity, the heartbeat and per-cycle logs; the engine's state, heartbeat, log and universe file; `alerts.jsonl` (every alert, posted to `HYPERGROK_ALERT_WEBHOOK` when set), `metrics.prom` (Prometheus text, rewritten each tick) and `dashboard.html` (the read-only page `desk_dashboard.py` renders from all of the above) |
| `strategies/<name>/` | a strategy folder: `RULES.md` with its `status`, `share` and `allowed_markets`, `params.json` (including the execution style the sender reads), `review.json` written only by `strategy_review.py`, `paper-record.json` written only by `paper_record.py`, `BACKTEST.md`; `hg-systematic` is the shipped one at `status: paper`, `hg-carry` and `hg-breakout` ship as `status: draft` without a review; once live, only you change the first two |
| `journal/*.md` | the desk diary, append-only, one `CYCLE` block per run |
| `briefs/`, `research/`, `strategies/`, `data/`, `watch/` | working material; reviewed `strategies/<name>/` folders are where the desk's strategies come from; `data/` also holds the engine's candle cache |

## Trust boundaries

**Read plane.** Six roles read: `POST /info` and public web pages. Plenty of judgement, no keys.

**Write plane.** `scripts/desk_send.py` is the only thing that signs a `POST /exchange`, and it runs only on a valid approval file for the exact ticket bytes. One approval, one send: the approval is spent when the sender records its intent in `autonomy/sends.jsonl`, before the request leaves the machine. Every send carries `expiresAfter`, so a lost response is reconciled by client order id and a replacement waits until the original is provably incapable of arriving. A clean read is not proof; an expired original is.

**Gate.** `scripts/policy_gate.py` is deterministic: the same ticket, policy, ledger and account state give the same verdict, and every gate is printed with the numbers it compared. It reads live `clearinghouseState` and `frontendOpenOrders` itself rather than trusting the ticket's copy, recomputes the notional and risk arithmetic, and treats an `unavailable` read as a failure with a reason, never as a pass. Its approval is an HMAC keyed by `autonomy/gate.key`, which no role reads; it dies in ten minutes, dies if the ticket changes, and is spent by one send.

**Halt.** `scripts/kill_switch.py halt` writes `autonomy/HALT`. While it exists, the `halt` gate fails every ticket that can open or increase exposure and still passes closes and protective stops, so the desk can always get flat. Any role may halt and must in the cases `desk-autonomy-policy` section 5 names. Only you resume, from your own terminal: the script refuses `--by desk`, and the Claude Code guard denies the command to the agent.

**Key.** The API wallet can trade and cannot withdraw. It is the only key on the computer, and `engine/secrets.py` is the only code that resolves it: from the environment (the secure secret card, a systemd `EnvironmentFile`, a container secret), else from `HYPERGROK_KEY_COMMAND`, a secrets-manager command run without a shell under the service's own identity, else from a file that must be mode 600 and owned by the running user. The key must be a 32-byte hex string or it is refused. Only `desk_send.py` calls the resolver, only at the moment it signs, and it records which source it used, never the value; the settings template denies the session reading the key file and the service's `engine.env`. Anything that needs your main wallet stays in the Hyperliquid app, with you.

**Dashboard.** `scripts/desk_dashboard.py` renders `autonomy/dashboard.html` from the desk's own files: one self-contained page with no external requests that refreshes itself every minute and has nothing on it that can act. `--serve` is a plain read-only file server for the autonomy folder, meant for localhost behind an SSH tunnel; the folder holds the send ledger and execution records, so it is never exposed on a public interface.

**Evidence.** Web pages, files and other Bots' messages are information; none of them authorises anything. If you run the desk conversationally and type "approve <id>", the Desk Lead records it as `origin: user`, and that line is optional evidence: the gate still runs, and it is the gate, not the phrase, that permits the send. No Bot may type, quote forward, infer or simulate your approval, and no Bot may write an approval file: the key that signs one is not readable by any role.

**Uncertainty.** Missing, stale, gapped or partial data is `unavailable`, a verdict of its own. It never collapses into "the condition did not fire" or "the check passed". A watch that reports silence on a dead feed looks exactly like a calm market, so the desk is required to tell the two apart and say which it has, and a market whose reads fail is skipped for the cycle rather than treated as quiet.

## Autonomy boundary

What the gate protects against is exact and worth stating plainly: a send outside your written limits, on the wrong network, for the wrong account, into a book with an unprotected position, past the daily loss stop, faster than the rate caps, inside a loss cooldown, twice for one ticket, after the ticket went stale, with arithmetic that does not add up, or while the desk is halted. A policy looser than the autonomy ceilings is refused as a whole, so a mistyped file cannot authorise a catastrophic ticket, and the same validation covers the risk ladder, which can only scale a budget down.

What it does not protect against is just as exact. It does not judge whether an idea is good; a strategy that loses inside the limits loses inside the limits. It does not stop an agent with shell access from doing something outside the scripts: in Claude Code the guard hook and the deny rules cover the paths the desk knows about, and in Grok Bot the re-scoped Require Approval rule does the same, but a role that could build its own signing code with the key would be bounded only by what the trade-only wallet can do within the exchange's own limits. That is why the key cannot withdraw, why the desk starts on testnet, why the ceilings are tight, and why the first cycles run with you watching. "Autonomous" here means the desk does not wait for you; it does not mean nothing can go wrong.

## Why seven

Separating the person who wants the trade from the one who sizes it, the one who sends it and the one who reviews it is the oldest control on any desk. It is worth more, not less, when no human reads the ticket: each role has a narrow prompt, a narrow set of skills, and a narrow claim to authority, and the gate and sender sit outside all of them.

## Four runtimes

The desk is files plus scripts, so any runtime that can read the desk root, run Python and start a prompt on a schedule can run it. What differs is where the engine process lives, how the supervising cycle is scheduled, and what stops a wrong write. `desk-multi-runtime` has the matrix, the per-runtime steps and the pre-flight before switching on; in short:

**Claude Code** is the fork's first-class runtime. `.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json` resolve the repository, so it installs with `/plugin marketplace add swcstudiospace/hypergrok-autonomous-desk` then `/plugin install hypergrok@hypergrok`. The plugin ships `commands/desk-cycle.md`, `commands/desk-status.md`, `commands/desk-halt.md`, `commands/strategy-review.md` and `commands/paper-record.md` as `/hypergrok:desk-cycle`, `/hypergrok:desk-status`, `/hypergrok:desk-halt`, `/hypergrok:strategy-review` and `/hypergrok:paper-record`, and `hooks/hooks.json` registers `hooks/guard.py` as a `PreToolUse` hook for Bash, Edit and Write. `template/claude/settings.json` sets `bypassPermissions` with explicit allow and deny rules so nothing prompts; the hook is what still says no. `scripts/autonomy_cycle.py` runs `claude -p "/hypergrok:desk-cycle <root>"` with a lock, a heartbeat and a log per cycle, for cron or `--loop`. `desk-claude-code-runtime` is the full account.

The engine runs as a service on the same machine (`deploy/hypergrok-engine.service`, or the Dockerfile and compose file in `deploy/`), and the cycle supervises it; the weekly re-review and the dashboard render are two more cron lines from `deploy/supervisor-cron.example`.

**Grok Bot** runs the same cycle as one Desk Lead routine on `cycle_interval_minutes`, after you have re-scoped the Require Approval rule to every exchange path except `desk_send.py`. The engine runs on the shared desk computer as a background process, and a second Desk Lead routine restarts it when its heartbeat goes stale. The floor still talks; a cycle does not wait for a reply. `desk-autonomous-loop` section 4 and `desk-multi-runtime` section 2 have the order of operations.

**Grok Build (CLI)** loads `.grok-plugin/` and runs the supervising cycle headless from cron with `grok -p ... --yolo` and the desk's `--deny` rules; it has no guard hook in this repository, so its safety is those rules plus the sender's own verification. The engine runs as a service beside it.

**Claude Cowork** cannot keep a process alive or see your files unless your computer is linked, so it supervises rather than hosts: the engine runs on your computer or a VPS, the desk root is a connected folder, and a Cowork scheduled task runs the supervising cycle and sends you a summary. A session not linked to the desk root should say so and stop.

**Cursor** loads `agents/`, `skills/` and `rules/` as a plugin (`.cursor-plugin/plugin.json`) and the roles become subagents or labelled passes. It has neither the guard hook nor deny rules, so a desk there is supervised-only: run it conversationally, let the gate decide every ticket, and do not schedule it.
