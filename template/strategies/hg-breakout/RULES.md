---
name: hg-breakout
status: draft
owner: user
share: 0.5
version: 1
params: params.json
engine: scripts/strategy_engine.py
---

# hg-breakout

A range-breakout book: it buys closes above the prior week's high and sells closes below the prior week's low, in ATR units and cross-sectionally ranked, with a shorter momentum term as confirmation, a tighter stop and a five-day maximum hold.

## hypothesis

A close outside a multi-day range on a liquid perp is more often the start of a move than its end, because it forces stops and re-hedging on the wrong-footed side; the claim is falsified if a fresh review's stop rate exceeds sixty percent, or if the out-of-sample half is negative, or if the strategy's daily-return correlation with `hg-systematic` in `strategy_correlation.py` is above 0.7.

## Status

`status: draft` as shipped: review it on your own desk before setting `paper`.

## Rules

Factors: breakout (distance of the close beyond the prior 168-hour high or low, in ATR(24) units, zero inside the range) at weight 0.7 and momentum (48-hour and 168-hour returns, vol-normalised) at weight 0.3. Every four hours: exit a position whose score crossed zero against it after 24 hours, or one held 120 hours; enter coins scoring past plus or minus 1.0 within this strategy's share of the position budget. Entries are maker-first with a tighter 0.5 bps offset and a 2.5 ATR stop, because breakouts that work do not wait.
