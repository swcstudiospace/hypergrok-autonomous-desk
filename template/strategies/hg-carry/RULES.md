---
name: hg-carry
status: draft
owner: user
share: 0.5
version: 1
params: params.json
engine: scripts/strategy_engine.py
---

# hg-carry

A slow funding-carry book meant to sit beside `hg-systematic` with a low correlation to it: it holds the side of the market that is being paid to hold, filtered by longer momentum so it does not lean against a trend, and it trades on an eight-hour clock with two-day minimum holds.

## hypothesis

Perpetual funding on liquid Hyperliquid markets is persistent over days, and the side that collects it earns a premium that outlives the cost of holding, provided the position is not fighting a multi-week trend; the claim is falsified if a fresh review's out-of-sample or recent window is negative, or if the daily-return correlation with `hg-systematic` in `strategy_correlation.py` stays above 0.7, in which case it is not a second bet.

## Status

`status: draft` as shipped: run `scripts/strategy_review.py` on your own desk and read the result before setting `paper`. The rest of the ladder is as in `desk-strategy-research`.

## Rules

Factors: carry (168-hour mean funding, annualised, sign flipped so positive means longs are paid) at weight 0.7 and momentum (72-hour and 336-hour returns, vol-normalised) at weight 0.3; no reversion, breakout or open-interest term. Every eight hours: exit a position whose score crossed zero against it after a 48-hour minimum hold, or one held 240 hours; enter coins scoring past plus or minus 1.0 until this strategy's share of `max_positions` is used. Entries are maker-first with a 3.5 ATR stop. Sizing, regime and universe rules are the engine's.
