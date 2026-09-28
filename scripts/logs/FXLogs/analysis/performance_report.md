# FX closed-trade performance

Export contains 16 closed trades; opening times 2026.09.22 17:53:51 to 2026.09.28 03:19:51; closing times 2026.09.23 16:54:36 to 2026.09.28 11:00:25 (export/server timestamps).

Net = profit + swap + commission, in unspecified account currency. Ranked by total realised net profit. A dash means no closed trades in this export, not a zero return. Counts are in parentheses.

| Pair | M5 net (n) | M15 net (n) | M30 net (n) | Observed leader |
|---|---:|---:|---:|---|
| AUDCAD | — | — | — | Insufficient comparison |
| AUDNZD | -0.27 (1) | -0.26 (1) | — | M15 (both negative) |
| AUDUSD | — | — | — | Insufficient comparison |
| CADCHF | — | — | — | Insufficient comparison |
| CHFJPY | 165.34 (2) | -153.32 (1) | 0.05 (2) | M5 |
| EURAUD | 160.36 (1) | — | — | Insufficient comparison |
| EURGBP | — | — | — | Insufficient comparison |
| EURNZD | — | -90.72 (1) | — | Insufficient comparison |
| GBPAUD | — | 158.99 (1) | -114.23 (1) | M15 |
| GBPJPY | 249.99 (3) | 148.14 (1) | 148.12 (1) | M5 |
| GBPUSD | — | — | — | Insufficient comparison |
| USDCAD | — | — | — | Insufficient comparison |
| USDCHF | — | — | — | Insufficient comparison |

## Limits

Only 16 closed trades across six pairs: these are descriptive results, not established best timeframes. EURAUD and EURNZD each have only one timeframe with closed trades. AUDNZD differs by only 0.01; both outcomes are losses after swap. GBPJPY M5 leads by total profit but averages about 54.7 gross pips per trade versus 80 on M15 and M30. Lot sizes vary from 0.20 to 0.31 among closed trades, and logged balance-based sizing changed from 0.02 to 0.03 lots per 1000. Total money profit is not a controlled risk comparison.

14 trades matched directly by ticket; two (EURNZD and GBPAUD) matched by symbol and unique logged magic number. Log timestamps differ from export timestamps; joins do not rely on clock alignment. Thirteen logged opening tickets have no closure in this export: they may remain open or be absent from the export. Floating P/L is unknown, and closed-trade drawdown excludes intratrade losses. The logs identify PB_EMA_MT4_EA, not the Grid_Forex variant.

Detailed metrics are in performance_by_pair_timeframe.csv; trade-level audit is in matched_closed_trades.csv.
