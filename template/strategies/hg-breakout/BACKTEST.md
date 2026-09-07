# hg-breakout backtest record

This folder ships as `status: draft`. The review below was produced on 2026-09-07 by `scripts/strategy_review.py` on real Hyperliquid mainnet candles and funding, with the criteria in `template/strategy-criteria.json` (validation floors pinned: open interest above $10M, 24h volume above $5M, top 20 by open interest). The verdict was **REJECTED**. It is recorded here because a rejected review is a finding, not a reason to nudge a parameter and rerun. No number here is a forecast.

## Review, 2026-09-07 (20 coins, 4999 hourly bars, 208 days, $10,000 initial equity)

```
       overall: 208.2d  return +9.30%   ann +15.6%   vol 24.3%  sharpe 0.64   maxDD -21.79%  trades 278  win 28.8%  PF 1.11  fees 290  funding +98  hold 41h
     in_sample: 125.0d  return +17.42%  ann +46.9%   vol 23.4%  sharpe 2.00   maxDD -11.79%  trades 142  win 32.4%  PF 1.41
 out_of_sample:  83.3d  return -6.91%   ann -31.4%   vol 25.6%  sharpe -1.23  maxDD -20.81%  trades 136  win 25.0%  PF 0.83
        recent:  30.0d  return +13.48%  ann +153.9%  vol 32.5%  sharpe 4.73   maxDD -7.92%   trades 51   win 33.3%  PF 1.98

  perturbation weights tilt -0.2        return  +1.46%  maxDD -21.47%  trades 289
  perturbation weights tilt +0.2        return +10.74%  maxDD -22.04%  trades 276
  perturbation entry_threshold -0.25    return +13.08%  maxDD -19.68%  trades 332
  perturbation entry_threshold +0.25    return  +9.94%  maxDD -20.48%  trades 260
  perturbation stop_atr x0.75           return  +3.10%  maxDD -27.70%  trades 301
  perturbation stop_atr x1.25           return +11.44%  maxDD -21.03%  trades 268

  [ok]   history-complete: every coin in the ranked universe was read
  [ok]   trades: 278 vs min 40
  [ok]   days: 208.2 vs min 120
  [ok]   profit-factor: 1.11 vs min 1.1
  [FAIL] drawdown: -21.79% vs max -15.0%
  [ok]   fee-load: 2.90% of equity vs max 5.0%
  [FAIL] out-of-sample: OOS -6.91% vs min 0.0%
  [ok]   recent-window: last 30d +13.48% vs floor -5.0%
  [ok]   long-history: 833d on 20 coins at 4h bars: return +53.83%, maxDD -17.66%, 1248 trades
  [ok]   wide-universe: 208d on 32 coins at 1h bars: return +3.21%, maxDD -25.20%, 378 trades
  [ok]   robustness-worst: worst perturbation +1.46% vs floor -10.0%
  [ok]   robustness-fraction: 100% of perturbations positive vs min 50%
```

## Reading

Breakout is the highest-turnover folder the desk ships (278 trades in 208 days, $290 of fees on $10,000) and the one whose drawdown the criteria refuse: -21.79% against a -15% ceiling, and -25.2% on the wide universe. Every perturbation made money and the in-sample third was strong, but the out-of-sample third gave a fifth of the equity back, which is the shape of a strategy that works in trends and bleeds in chop. The long-history run on 4-hour bars (+53.83% over 833 days, 1248 trades) is the largest number in any shipped record and is quoted here for that reason: it is one backtest of a rule set that failed two of the criteria on the hourly window, and the drawdown there was -17.66%.

The daily-return correlation with `hg-systematic` on the reviewed curves was 0.16 and with `hg-carry` 0.22, so the folder is a separate bet. Separate is not the same as good.

## Universe sensitivity

Earlier the same day, under the live policy's $20M volume floor, the review kept 15 coins and returned +18.63% (maxDD -12.89%, eligible); an hour later, after a rate limit dropped three coins, 12 coins returned +2.69% (rejected on profit factor). Same code, same window. That is why the criteria now pin validation floors, retry rate limits and fail a review whose universe was not fully read, and why every number in this file states its coin count.

## What would change the verdict

A folder that keeps breakout's entry but cuts its drawdown, most likely through a smaller `gross_scale` or an earlier time stop, is a different folder with its own hypothesis and record. The risk ladder in `autonomy.json` does not rescue a strategy from its own drawdown; it only shrinks the desk after the fact. Until a folder passes on every window, this one stays `draft`.

## Reproduce

```bash
python3 /workspace/hypergrok/scripts/strategy_review.py --desk-root /workspace/trading-desk --strategy hg-breakout
python3 /workspace/hypergrok/scripts/strategy_correlation.py --desk-root /workspace/trading-desk
```

Both read public data only. Quote any rerun with its date and its coin count.
