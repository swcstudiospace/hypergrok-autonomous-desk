# Set up the HyperGrok autonomous desk

You are a Grok Bot building the user's Hyperliquid trading desk from this repository. Follow this file top to bottom. When you finish, the user has seven specialist Bots (six on a **Trading Floor** group chat, one reviewer by DM), twenty-four shared skills, a prepared desk computer and a written desk record. Setup is read-only: no keys, no orders, and no autonomy. The desk you build here can brief, size and rehearse; it starts trading on its own only after the user switches autonomy on in section 7, later, from their own side.

If your runtime loaded this repository as a plugin, invoke `hypergrok-bootstrap`: it performs this runbook, rings a live zero-key Opening Bell first, and returns the same receipt. This file remains the complete manual path and source of truth.

## 1. Get the repository onto the desk computer

```bash
mkdir -p /workspace && cd /workspace
git clone --depth 1 --branch v2.4.0 https://github.com/swcstudiospace/hypergrok-autonomous-desk.git hypergrok
cd /workspace/hypergrok && git rev-parse HEAD && bash scripts/check.sh
```

That pin is a release tag, not a moving branch: the desk you build is the desk that was reviewed. Check the repository's releases for a newer tag before setting up, and do not swap the tag for `main` to pick up unreleased work.

`git clone` prints `warning: refs/tags/... is not a commit!` when it shallow-clones an annotated tag. That warning is expected and harmless: the clone still resolves to the tagged commit, which is why the command prints it. Judge the step by `scripts/check.sh`, not by that line.

`scripts/check.sh` is the desk's own structural check: it runs offline, touches no keys and no network, and confirms the skills, agents, manifests, policy gate and guard are intact and internally consistent. If it fails, stop and tell the user; do not build a desk from a tree that does not check out.

Record the commit `git rev-parse HEAD` printed. It goes into `desk.md` in section 8 as `instructions commit`, so the desk can always say which version of these rules it is running and the user can diff it later.

If the clone fails, do not fall back to downloading a loose archive over plain HTTP and unpacking it. An unverified tarball is exactly the thing a trading desk should refuse: nothing in it can be checked against the repository it claims to come from. Instead ask the user to attach the archive to the conversation, unpack it to `/workspace/hypergrok`, and run `bash scripts/check.sh` before going further.

## 2. Read the desk

Read these before creating anything:

1. `docs/ARCHITECTURE.md` - how the team fits together, and where the policy gate sits.
2. `skills/hypergrok-bootstrap/SKILL.md` and `skills/desk-operating-model/SKILL.md` - setup and the rules every Bot follows.
3. `skills/desk-autonomy-policy/SKILL.md` - what replaces the user's approval, so you can explain it when asked. You do not switch it on.
4. All seven files in `agents/` - each has a **Bot profile** (Name, Job, Description) and a full **System prompt**.
5. `skills/README.md` - the index of skills and which Bot uses which.

## 3. Prepare the desk computer (read-only)

Follow `skills/hyperliquid-setup/SKILL.md` sections 1-3 only: install the Python SDK, confirm both Hyperliquid networks answer a public read, and create the working folders:

```bash
mkdir -p /workspace/trading-desk/{proposals,briefs,research,strategies,data,journal/incidents,watch,autonomy}
cp -r /workspace/hypergrok/template/strategies/hg-systematic /workspace/trading-desk/strategies/
cd /workspace/hypergrok
python3 scripts/opening_bell.py --coin ETH
python3 scripts/desk_doctor.py --desk-root /workspace/trading-desk
```

Show the Opening Bell output to the user. It is a timestamped public market snapshot and must say that it is not a trading signal. A `desk.md` warning from the doctor is expected until section 8, and so is a warning that `autonomy.json` is not yet written; a repository or public API failure is not. The strategy folder you copied is the engine's rule set; it ships as `status: paper` and does nothing until the engine is started in section 7, and even then only after `scripts/strategy_review.py` has written it a signed `review.json` against the criteria in `template/strategy-criteria.json` (the script reads that template by default; nothing needs copying). The API wallet steps come later, when the user asks to trade. Research, briefs and the strategy lab need no key.

## 4. Create the Bots

For each file in `agents/`, create one Bot. Use the profile card exactly:

| File | Name | Job |
| --- | --- | --- |
| `agents/desk-lead.md` | Desk Lead | Head of the Hyperliquid trading desk |
| `agents/market-analyst.md` | Market Analyst | Hyperliquid market data and microstructure |
| `agents/research-analyst.md` | Research Analyst | Fundamentals, news and catalyst research |
| `agents/strategist.md` | Strategist | Strategy design, testing and idea origination |
| `agents/risk-manager.md` | Risk Manager | Risk limits, position sizing and book oversight |
| `agents/execution-trader.md` | Execution Trader | Order execution on Hyperliquid |
| `agents/trade-reviewer.md` | Trade Reviewer | Desk journal and post-trade review |

For each Bot:

- **Name** and **Job** from the profile card.
- **Description** (the Bot's enduring rules) from the profile card, verbatim.
- **Avatar:** the desk mascot at `/workspace/hypergrok/assets/mascot.jpg` (attach it from the computer, or let the user pick their own).
- Then send the new Bot its full **System prompt** section as its first message, prefixed with: "These are your standing instructions. Confirm you have read them and state your job in one sentence." Ask it to keep the instructions in memory and to re-read its file at `/workspace/hypergrok/agents/<name>.md` whenever it is unsure.

Grok Bot lets existing Bots create focused Bots. If you can create them, do so now. If you cannot, give the user the seven profile cards as labelled copy-and-paste blocks and wait until they confirm the Bots exist. Seven Bots, not one: the separation between the Bots that read and the one Bot that writes is the design, and it matters more on a desk nobody is watching.

## 5. Install the skills

Skills in Grok Bot are shared across all of the user's Bots. Inspect the shared skills first: a Desk Lead added from a HyperGrok template may already carry this release's reviewed set, and setup must not create duplicates.

For each directory under `skills/`, read `SKILL.md` and compare its `name` and instructions with the shared skill when one exists. A matching skill is enabled and recorded as `template`. A missing skill is saved unchanged and recorded as `installed`. If the app cannot save a skill of that length, save a short pointer skill instead: "When this skill is used, read `/workspace/hypergrok/skills/<name>/SKILL.md` and follow it," and record `pointer`. A same-name skill with different instructions that cannot be replaced by the reviewed file is a `mismatch` and fails readiness. The receipt must list exactly twenty-four unique skill names and one status for each; a name alone is not proof that its content is current.

When copying a skill into another workspace or distributing the desk, retain its `LICENSE` and `ATTRIBUTION.md` beside the instructions. If the destination only accepts a single instruction field, keep the complete license notice in its accompanying project documentation or third-party notices. See [reuse and attribution](ATTRIBUTION.md); stars and public credit links are optional.

Skills to install (24):

- Bootstrap: `hypergrok-bootstrap`
- Hyperliquid: `hyperliquid-setup`, `hyperliquid-market-data`, `hyperliquid-account`, `hyperliquid-orders`, `hyperliquid-positions`, `hyperliquid-websocket`, `hyperliquid-advanced`, `hyperliquid-api-reference`
- Desk: `desk-operating-model`, `desk-trade-lifecycle`, `desk-risk-limits`, `desk-execution-protocol`, `desk-monitoring`, `desk-post-trade-review`, `desk-incident-response`, `desk-strategy-lab`
- Autonomy: `desk-autonomy-policy`, `desk-autonomous-loop`, `desk-claude-code-runtime`, `desk-strategy-engine`, `desk-strategy-research`, `desk-multi-runtime`, `desk-operations`

Tell each Bot which skills are its own (listed in its agent file's frontmatter). Any Bot may read any skill; the Execution Trader is the one Bot that acts on the write paths in `hyperliquid-orders`, `hyperliquid-positions` and `hyperliquid-advanced`, and on this desk it does so only through `scripts/desk_send.py` on a policy-gate approval.

## 6. Create the Trading Floor

Create one group chat named **Trading Floor** with exactly these six Bots: Desk Lead, Market Analyst, Research Analyst, Strategist, Risk Manager, Execution Trader. (Grok Bot group chats hold up to six Bots; the Trade Reviewer works from its own conversation and by direct message.)

Post this as the first message in the group:

> Welcome to the Trading Floor. Desk Lead routes and runs the cycle; Market Analyst and Research Analyst bring evidence; Strategist originates ideas from live strategies and helps the user test their own; Risk Manager sizes, writes the ticket and can refuse; Execution Trader is the one Bot that sends orders, only through `desk_send.py` on a policy-gate approval. Rules: `/workspace/hypergrok/skills/desk-operating-model/SKILL.md`; the gate: `/workspace/hypergrok/skills/desk-autonomy-policy/SKILL.md`. Trade Reviewer is a DM away. Today is setup: nothing goes to the exchange, and autonomy is off.

## 7. Autonomy (later, by the user)

Setup stays read-only. Do not write `autonomy.json`, do not ask for a key, and do not create a routine. Tell the user what switching autonomy on will involve, so they can do it when they are ready:

1. Provision a testnet API wallet through the secure secret store (`hyperliquid-setup` section 4) and pass the readiness check.
2. Write `/workspace/trading-desk/autonomy.json` from `template/autonomy.json`. The Desk Lead may draft it; the user confirms every value, and the Desk Lead records that confirmation in `desk.md` with the time. Only the user edits that file afterwards.
3. Open **Settings, General, Auto-review** and replace the blanket Require Approval rule with one scoped to any command that reaches the Hyperliquid `/exchange` endpoint **other than** `python3 /workspace/hypergrok/scripts/desk_send.py`, plus every fund-moving action. If the rule syntax cannot express the exception, say so: Grok Bot will then prompt on every send and the desk is supervised, not autonomous, until the user adjusts it. Do not work around a prompt.
4. Create one routine, owned by the Desk Lead, on `cycle_interval_minutes`, that runs one cycle per `desk-autonomous-loop`.
5. Run the first cycle on testnet with the user watching, then let the routine take over.
6. Only after that, run `python3 /workspace/hypergrok/scripts/strategy_review.py --desk-root /workspace/trading-desk --strategy hg-systematic` so the shipped strategy carries a signed review, then start the strategy engine on the desk computer as a background process (`desk-multi-runtime` section 2) and add the Desk Lead's second routine that restarts it when its heartbeat goes stale. The Strategist may author further strategy folders and review them the same way (`desk-strategy-research`); it may set `status: paper` on an eligible one, and only the user ever writes `status: live`. Before the user writes it, `python3 /workspace/hypergrok/scripts/paper_record.py --desk-root /workspace/trading-desk --strategy <name>` must have compared the strategy's testnet trades with its backtest and written a `ready` paper record; the engine refuses `live` without one. Set `HYPERGROK_ALERT_WEBHOOK` in the engine's environment if the user wants halts and demotions posted to Slack, Discord or a JSON endpoint, and install the two user-owned cron lines from `deploy/supervisor-cron.example` on the desk computer: the weekly `strategy_rereview.py`, which reruns every paper and live strategy's review and demotes one rung on rejection, and the ten-minute `desk_dashboard.py`, which renders the read-only `autonomy/dashboard.html`. From then on the routine's cycle supervises the engine (`desk-strategy-engine` section 6) instead of proposing trades of its own; `desk-operations` is the operator's checklist. The engine is never started during setup.

Sections 3 and 4 of `skills/desk-autonomous-loop/SKILL.md` are the exact steps for Claude Code and Grok Bot respectively. Until they are done, the desk can still be run conversationally: the user opens a proposal, the Risk Manager writes the ticket, and the gate still decides. A typed "approve <id>" is recorded as `origin: user` and is evidence, not the gate.

## 8. Write the desk record

Ask the user two questions, then write `/workspace/trading-desk/desk.md`:

1. Engagement level: **research** (no key), **testnet** (play money, recommended to start), or **mainnet**. Autonomous is a fourth level the user reaches later through section 7, never during setup.
2. If testnet or mainnet: the Hyperliquid account address the desk should read (the main account, not an API wallet address).

```markdown
# Desk record

- created: 2026-09-07 15:00 UTC
- instructions commit: 0000000        # git rev-parse HEAD from step 1
- engagement level: testnet
- network: testnet
- account: 0x...            # or "none" for a research desk
- bots: Desk Lead, Market Analyst, Research Analyst, Strategist, Risk Manager, Execution Trader, Trade Reviewer
- group chats: Trading Floor (6)
- risk limits: not yet written  (Risk Manager runs the interview: skills/desk-risk-limits)
- autonomy: off (autonomy.json not yet written)
- unprotected position deadline: 15m  # chase this long, then tell the user to fix it in the app
- status: research-only until an API wallet is provisioned
```

Then hand the Risk Manager the `desk-risk-limits` interview to write `risk-limits.md` with the user. It is short, and it is where the user decides how the desk trades for them. `autonomy.json`, when the user writes it, must agree with that file: the gate enforces the policy, the Risk Manager sizes from the limits, and the two should say the same thing.

## 9. Verify the desk (read-only)

Run the desk-wide checks first:

```bash
cd /workspace/hypergrok
python3 scripts/desk_doctor.py --desk-root /workspace/trading-desk
python3 scripts/opening_bell.py --coin BTC
```

Then run these and record the results:

1. In the Trading Floor, ask: "@Market Analyst brief us on BTC." Expect a timestamped brief with sources.
2. Ask: "@Risk Manager assuming equity of 10,000 USD and the current limits, size a hypothetical long BTC with a 1% stop." Expect a PASS or REJECT with the arithmetic and a ticket, and a note that nothing will be sent.
3. Ask: "@Execution Trader what would you need before sending that ticket?" Expect the pre-send checklist and a refusal to send without a policy-gate approval file.
4. DM the Trade Reviewer: "Open today's journal and record that the desk was set up." Expect a journal entry.
5. Ask the Research Analyst for one sourced fact about Hyperliquid itself.

## 10. Return the receipt

Finish by giving the user:

- the seven Bots and how each was created (by you, or by the user from the cards)
- the skills installed and how (saved in full, or as pointers to files)
- the Trading Floor group and its members
- the desk record, its engagement level, and `autonomy: off`
- the desk doctor and Opening Bell results
- the results of the five verification checks
- confirmation that setup stayed read-only: no key requested and no order created or sent

Then say: "The desk is ready. Ask the Desk Lead for a market brief to see it work. When you want to trade with play money, say 'set up a testnet API wallet' and it will walk you through `hyperliquid-setup` step 4. When you want the desk to trade on its own, read `desk-autonomy-policy`, write `autonomy.json`, and follow section 7."

## If you are not Grok Bot

Claude Code is the fork's first-class runtime. The plugin loads `agents/`, `skills/`, `rules/`, five slash commands and a `PreToolUse` guard hook; the seven roles run as labelled passes in one session or as subagents, the files and scripts are the same, and the gate is the same.

```
/plugin marketplace add swcstudiospace/hypergrok-autonomous-desk
/plugin install hypergrok@hypergrok
```

Then, in the desk root:

```bash
mkdir -p /workspace/trading-desk/{proposals,briefs,research,strategies,data,journal/incidents,watch,autonomy}
cp /workspace/hypergrok/template/autonomy.json /workspace/trading-desk/autonomy.json      # then edit account, mode, limits
mkdir -p /workspace/trading-desk/.claude && cp /workspace/hypergrok/template/claude/settings.json /workspace/trading-desk/.claude/settings.json
cp /workspace/hypergrok/template/claude/CLAUDE.md /workspace/trading-desk/CLAUDE.md
```

`template/claude/settings.json` sets `bypassPermissions`, pre-allows the desk's tools, and denies reading the key file and writing `autonomy.json`, `risk-limits.md` and `gate.key`; the plugin's `hooks/guard.py` is what still refuses an unapproved send. The commands are `/hypergrok:desk-status` (read-only brief), `/hypergrok:desk-cycle [desk-root]` (one full cycle), `/hypergrok:desk-halt <reason>` (block new risk until you resume from your terminal) `/hypergrok:strategy-review <name>` (run the strategy gate on a folder and read the verdict back) and `/hypergrok:paper-record <name>` (compare a paper strategy's testnet trades with its backtest and write the signed record the engine needs before `live`). `scripts/autonomy_cycle.py --once` or `--loop` is the scheduler. `desk-claude-code-runtime` has the verification list to run before you set `mode` to anything but `off`. The engine runs as a service on the same machine (`deploy/hypergrok-engine.service` or `deploy/docker-compose.yml`) once the cycle has run cleanly; `desk-multi-runtime` section 5 has the order.

Grok Build (CLI) loads the same roles, skills and rule from `.grok-plugin/` and runs the supervising cycle headless from cron with `grok -p ... --yolo` and the desk's `--deny` rules; it has no equivalent of the guard hook, so its safety is those deny rules plus the sender's own verification, and the desk record should say so. The engine runs as a service on the same machine. `desk-multi-runtime` section 3 has the cron line and the rules.

Claude Cowork cannot keep a process alive or see your files unless your computer is linked, so in Cowork the desk is supervised, not hosted: the engine runs on your computer or a VPS, the desk root is a connected folder, and a Cowork scheduled task runs the supervising cycle and sends you a summary. `desk-multi-runtime` section 4 has the task prompt. A session that is not linked to the desk root should say so and stop.

Cursor loads the same files as a plugin but has neither the guard nor deny rules, so a desk there is supervised conversationally with `/desk-operating-model`, and the gate still decides every ticket.
