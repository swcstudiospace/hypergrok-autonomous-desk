---
name: hg-systematic
status: paper
owner: user
share: 1.0
version: 1
params: params.json
engine: scripts/strategy_engine.py
---

# hg-systematic

A cross-sectional, cost-disciplined systematic strategy over the liquid Hyperliquid perp universe. The engine (`scripts/strategy_engine.py`) runs it on a one-minute clock for risk and on a four-hour clock for decisions. Every ticket it produces goes through `policy_gate.py` and `desk_send.py` like any other; the engine has no other path to the exchange.

## hypothesis

Liquid perps trend over days and mean-revert over hours, and funding pays the side the crowd is not on; combining the three with strict cost discipline should beat holding cash after fees, and the claim is falsified if the out-of-sample half of any fresh review is negative or the strategy's live exit mix stops resembling the backtest.

## Status

`status: paper` means the engine trades this rule set only while `autonomy.json` has `mode: testnet`. Change it to `status: live` in writing, in this file, when you have watched it on testnet and want mainnet. `status: draft` makes the engine observe and log without writing tickets. Only the user changes this line.

## Universe

Top `max_universe` (default 20) perps by open-interest notional on mainnet, with floors: 24h volume at least 20M USD, open interest at least 20M USD, exchange max leverage at least 5x, not delisted, not on the policy `denylist`. Rebuilt every 15 minutes into `autonomy/universe.json`. The policy's `allowed_markets` caps it: `["*"]` accepts the whole engine universe; a list intersects with it. On testnet the ranking uses mainnet liquidity and keeps only coins listed on testnet.

## Factors (hourly closed bars)

1. Momentum: the mean of the 48-hour and 168-hour log returns, divided by the coin's annualised EWMA volatility (48-hour span). Cross-sectional z-score.
2. Carry: minus the mean hourly funding over the last 72 hours, annualised. Positive when longs are paid. Cross-sectional z-score.
3. Reversion: (24-hour EMA of close minus close) in ATR(24) units. Positive when the coin is stretched below its short mean. Cross-sectional z-score.

Score = 0.5 z(momentum) + 0.3 z(carry) + 0.2 z(reversion), each z clipped to plus or minus 3.

## Regime (BTC)

Trend: the sign of BTC's 96-hour log return. Against the trend, new positions get half the free slots. Volatility: BTC's current EWMA vol against its own sampled history; at or above the 85th percentile every new position's risk budget is halved (`gross_scale`).

## Entries and exits

Every four hours (00, 04, 08, 12, 16, 20 UTC): close any held position whose score has crossed zero against it (after a 24-hour minimum hold) or that has been held 168 hours; then open, in order of absolute score, coins with score at or above 1.0 (long) or at or below minus 1.0 (short) until `max_positions` from the policy is reached. Entries are IOC at the mid moved by the policy's `max_slippage_bps`; a stop at 3 ATR(24) rides with the entry in one `normalTpsl` action.

## Sizing

Risk per trade is the policy's `max_risk_per_trade_pct` of live equity, times `gross_scale`, on the stressed stop distance (3 ATR plus slippage plus taker fees on both legs). Notional is then capped by a 1% daily-vol target, by `max_notional_per_trade_usd`, and by half of `equity x max_leverage`. Sizes round down to the market's `szDecimals`; anything under the 10 USD minimum is skipped.

## Protection and housekeeping (every minute)

Any open position without a resting reduce-only stop gets a `protect` ticket before anything else, and no entry is written while one exists. Positions that vanish (stop hit, closed elsewhere) are logged with their last unrealised PnL as a `realised_gain` or `realised_loss` event so the policy's loss cooldown has something to read. Three consecutive failed exchange reads halt the desk.

## Evidence

`BACKTEST.md` in this folder records what this rule set did on the last 208 days of hourly mainnet history, with the parameter sweep that produced these defaults and the ablations. Read the caveats there before promoting to live.
