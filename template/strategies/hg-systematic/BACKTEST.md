# hg-systematic backtest record

Run on 2026-09-07 with `scripts/engine_backtest.py` on mainnet hourly candles and funding from Hyperliquid's public `/info` endpoint: 4,999 bars per coin from 2026-02-10 to 2026-09-07 (208 days), the top 18 perps by open interest that passed the liquidity floors that day (BTC, ETH, HYPE, ZEC, SOL, XRP, LIT, PUMP, NEAR, XMR, LINK, DOGE, ENA, TAO, BNB, UNI, ARB, JUP), 10,000 USD starting equity, limits 0.5% risk per trade, six positions, 5,000 USD max notional, 3x, 10 bps slippage each way, 0.045% taker fee on both legs, funding accrued hourly from the exchange's own history. Fills at the next bar's open. Stops fill worse than their trigger.

## What the default parameters did

```
       overall: 208.2d  return +15.51%  ann +25.3%  vol 13.1%  sharpe 1.93  maxDD -5.10%  trades 128  win 35.9%  PF 1.45  fees 137  funding -84  hold 79h  exits {max hold 23, signal 31, stop 70, end of data 4}
     in_sample: 125.0d  return  +3.24%  ann  +9.3%  vol 12.2%  sharpe 0.76  maxDD -4.58%  trades  80  win 33.8%  PF 1.09
 out_of_sample:  83.3d  return +11.89%  ann +49.2%  vol 14.3%  sharpe 3.44  maxDD -5.10%  trades  48  win 39.6%  PF 2.14
```

The raw record, including every trade, is in `backtest-2026-09-07.json`.

## How the defaults were chosen, and why you should not trust the headline

The first configuration tried (hourly decisions, no minimum hold, 2 ATR stops, a six-hour reversion factor) lost 46% over the same period: 1,380 trades, 1,806 USD of fees on 10,000 USD of equity, a 42% win rate and a profit factor of 0.79. Its reversion factor alone, run by itself, lost 98%. The lesson is not subtle: on this exchange, at this cost, a fast systematic book is a fee machine. Everything that followed was about turnover.

Two sweeps of principled changes, all with fixed weights and no fitting of thresholds to the data:

| configuration | return | sharpe | maxDD | trades | fees | IS | OOS |
| --- | --- | --- | --- | --- | --- | --- | --- |
| hourly, no min hold, 2 ATR (first try) | -45.6% | -4.28 | -49.3% | 1379 | 1802 | -22.5% | -29.8% |
| 4h decisions, 24h min hold, exit at zero | -24.4% | -1.92 | -39.4% | 651 | 950 | -19.5% | -6.1% |
| same, reversion removed | -3.6% | -0.18 | -39.8% | 783 | 1280 | +6.4% | -9.4% |
| same, slow momentum 48/168h, carry 72h | -7.6% | -0.39 | -35.2% | 532 | 847 | -11.3% | +4.2% |
| same plus 24h reversion at 0.2 weight | +11.2% | +0.63 | -29.6% | 387 | 658 | -16.1% | +32.5% |
| that with 3 ATR stops | +5.6% | +0.44 | -21.0% | 307 | 343 | -15.2% | +24.5% |
| 8h decisions, 48h min hold, 3 ATR | +18.1% | +1.34 | -12.9% | 247 | 300 | -4.3% | +23.5% |
| 4h, 3 ATR, entry threshold 1.0 (chosen) | +14.9% | +1.83 | -5.1% | 132 | 140 | +2.6% | +11.9% |
| 4h, 3 ATR, equal weights | -32.1% | -4.03 | -36.4% | 375 | 403 | -22.5% | -12.3% |
| 4h, 3 ATR, momentum 72/336h | +11.1% | +0.85 | -16.8% | 297 | 391 | +5.5% | +5.3% |
| 4h, 3 ATR, four positions | +1.6% | +0.15 | -17.8% | 247 | 285 | -9.2% | +11.8% |

With maker fees (0.015%) instead of taker the chosen configuration returns +16.1% and the others move by one to three points; costs matter but are not the whole story.

Read that table honestly. Changing the factor weights from 0.5/0.3/0.2 to equal weights turns +15% into -32% on the same data. The chosen row was picked because it trades least (one trade every 1.6 days), has the smallest drawdown, and is positive in both halves; it was not picked because it is "the best", and a row two lines away is a coin flip. Seven months is one regime. Sixty-plus of the 128 trades ended on their stop. Nothing here is a forecast, and the desk's own rule against return claims applies to this file.

## Ablation of the chosen configuration

Not rerun after the threshold change; from the same sweep family at threshold 0.75 the ranking was: removing momentum was the most damaging, removing carry next, and removing the short reversion factor helped at the fast settings and hurt at the slow ones. Rerun `engine_backtest.py --ablate` yourself before changing weights.

## Long history: 4-hour bars, 833 days

Added with v2.4.0, when `engine_backtest.py` gained `--bar-hours`. The same parameters (hour-denominated horizons converted to 4-hour bars) on 5,000 four-hour candles, about 833 days back to 2024-05, with the same fees, slippage, stop treatment and funding as above:

```
       overall: 833d  return +13.47%  sharpe 0.83  maxDD -7.06%
     in_sample:        return  +8.36%
 out_of_sample:        return  +4.72%
 worst perturbation: -4.85%
```

Two things are worth noticing, and neither is a forecast. The strategy did not lose money over a period four times longer than the hourly record, and the drawdown stayed inside the review's `long-history` floor of -25%, which is what that check now requires of every strategy. And +13.47% over 833 days is a much lower rate than +15.5% over 208 days: the hourly window is one stretch that treated the rules well, the longer window shows what the same rules did across more regimes, and it is still one backtest of one configuration on one exchange. The review's `long-history` check is run from these bars, and the `wide-universe` check (top 40 by open interest on the hourly window, return at least 0%) beside it; both are printed with their days, coins and trade counts in the review output.

The 1-hour record above and the maker-first blend (+16.4% at a 50% assumed maker fill rate) are unchanged by this run, and the fee rate in a live ticket now comes from the account's real tier in `autonomy/fees.json` rather than the 0.045% assumed here.

## Universe sensitivity

On 2026-09-07 a review run under the live policy's floors ($20M 24-hour volume, on a Monday morning) kept 15 coins and returned +4.50% (Sharpe 0.63, maxDD -9.0%, 130 trades, out-of-sample +8.27%) over the same 208 days on which the 20-coin run above returned +15.51%. Same code, same window, different universe. The live floor moves with the hour of the week, so a review taken on a quiet morning and one taken on a busy afternoon are not the same test; that is why `template/strategy-criteria.json` now pins the validation universe with `universe_floors` (volume at least $5M, open interest at least $10M, ranked by open interest) and why every number quoted from a review should carry its coin count. Neither figure is more true than the other; they measure the rules on two different sets of coins.

## Review under the pinned validation floors, 2026-09-07 (20 coins)

With `universe_floors` in place the review reads the same 20-coin universe whatever the hour. This is the run a desk should expect to reproduce, and it passed every check:

```
       overall: 208.2d  return +9.94%   ann +16.6%  vol 13.8%  sharpe 1.21  maxDD -8.19%  trades 159  win 34.0%  PF 1.24  fees 138  funding -98  hold 72h
 out_of_sample:  83.3d  return +12.35%  ann +51.0%  vol 12.7%  sharpe 4.02  maxDD -3.40%  trades 59   win 40.7%  PF 1.99

  [ok] history-complete: every coin in the ranked universe was read
  [ok] long-history: 833d on 20 coins at 4h bars: return +16.08%, maxDD -7.91%, 505 trades
  [ok] wide-universe: 208d on 32 coins at 1h bars: return +3.20%, maxDD -15.02%, 222 trades
  verdict ELIGIBLE
```

Three universes, three hourly answers over the same 208 days: +15.51% on the 20 coins ranked on the original date, +9.94% on the 20 coins ranked under the pinned floors, +3.20% on 32. The direction held and the size did not; read the smallest of them as the honest one. On the reviewed curves the strategy's daily-return correlation was 0.16 with `hg-breakout` and 0.18 with `hg-carry` (`scripts/strategy_correlation.py`), and an equal-weight blend of the three returned +7.44% with a -10.42% drawdown, which is not better than this folder alone. That is the finding the share budget should act on: the two new folders are separate bets, and neither has yet earned a share.

## Reproduce

```bash
python3 /workspace/hypergrok/scripts/engine_backtest.py --desk-root /workspace/trading-desk --hours 5000 --top 20 --ablate
python3 /workspace/hypergrok/scripts/engine_backtest.py --desk-root /workspace/trading-desk --hours 5000 --top 20 --bar-hours 4   # the long-history run
```

It reads the universe as of the day you run it, so the coin list and the numbers will differ from the ones above.
