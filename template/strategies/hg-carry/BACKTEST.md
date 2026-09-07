# hg-carry backtest record

This folder ships as `status: draft`. The review below was produced on 2026-09-07 by `scripts/strategy_review.py` on real Hyperliquid mainnet candles and funding, with the criteria in `template/strategy-criteria.json` (validation floors pinned: open interest above $10M, 24h volume above $5M, top 20 by open interest). The verdict was **REJECTED**. It is recorded here because a rejected review is a finding, not a reason to nudge a parameter and rerun. No number here is a forecast.

## Review, 2026-09-07 (20 coins, 4999 hourly bars, 208 days, $10,000 initial equity)

```
       overall: 208.2d  return +2.70%   ann +4.7%    vol 15.6%  sharpe 0.30   maxDD -10.77%  trades 150  win 28.7%  PF 1.06  fees 134  funding -168  hold 103h
     in_sample: 125.0d  return +6.35%   ann +18.0%   vol 17.1%  sharpe 1.05   maxDD -7.95%   trades 94   win 28.7%  PF 1.16
 out_of_sample:  83.3d  return -3.43%   ann -15.3%   vol 13.2%  sharpe -1.16  maxDD -7.31%   trades 56   win 28.6%  PF 0.88
        recent:  30.0d  return -0.43%   ann -5.3%    vol 13.9%  sharpe -0.38  maxDD -3.84%   trades 22   win 31.8%  PF 1.27

  perturbation weights tilt -0.2        return  -5.65%  maxDD -12.42%  trades 173
  perturbation weights tilt +0.2        return  -2.74%  maxDD -12.49%  trades 136
  perturbation entry_threshold -0.25    return  -9.23%  maxDD -17.23%  trades 218
  perturbation entry_threshold +0.25    return  +5.15%  maxDD  -8.91%  trades 106
  perturbation stop_atr x0.75           return  -2.65%  maxDD -13.01%  trades 180
  perturbation stop_atr x1.25           return  +0.34%  maxDD -10.02%  trades 132

  [ok]   history-complete: every coin in the ranked universe was read
  [ok]   trades: 150 vs min 40
  [ok]   days: 208.2 vs min 120
  [FAIL] profit-factor: 1.06 vs min 1.1
  [ok]   drawdown: -10.77% vs max -15.0%
  [ok]   fee-load: 1.34% of equity vs max 5.0%
  [FAIL] out-of-sample: OOS -3.43% vs min 0.0%
  [ok]   recent-window: last 30d -0.43% vs floor -5.0%
  [ok]   long-history: 833d on 20 coins at 4h bars: return +18.88%, maxDD -6.33%, 393 trades
  [ok]   wide-universe: 208d on 32 coins at 1h bars: return +17.36%, maxDD -14.54%, 180 trades
  [ok]   robustness-worst: worst perturbation -9.23% vs floor -10.0%
  [FAIL] robustness-fraction: 33% of perturbations positive vs min 50%
```

## Reading

The hourly record over the last 208 days is close to flat after fees, and the funding line is the reason: the folder paid $168 of funding on $10,000 while trying to collect it. Carry as a tilt on the 1-hour clock did not pay for itself in this window; the out-of-sample third lost money and four of six perturbations lost money, which is what the two robustness checks exist to catch.

The two longer views are better and should be held with the same suspicion. On 4-hour bars back to 2024-05 (833 days, 20 coins) the same rules returned +18.88% with a -6.33% drawdown, and on the 32-coin wide universe over the same 208 days +17.36% with a -14.54% drawdown. Three windows, three answers: a strategy whose result depends this much on the window and the universe has not earned a share of the book. The daily-return correlation with `hg-systematic` on the reviewed curves was 0.18 and with `hg-breakout` 0.22, so if a later review passes it would be a separate bet.

## What would change the verdict

Not a parameter nudge. A different decision clock (4-hour bars, where the long-history run lives) is a different strategy folder with its own hypothesis, review and record. Until such a folder passes on every window with the universe count stated, this one stays `draft`.

## Reproduce

```bash
python3 /workspace/hypergrok/scripts/strategy_review.py --desk-root /workspace/trading-desk --strategy hg-carry
python3 /workspace/hypergrok/scripts/strategy_correlation.py --desk-root /workspace/trading-desk
```

Both read public data only. Quote any rerun with its date and its coin count; two reviews on different universes are not comparable.
