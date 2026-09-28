# FX log analysis

Source: six MT4 logs dated 22–28 September 2026. They identify PB_EMA_MT4_EA on 13 pairs across M5, M15 and M30. These are activity logs, not Strategy Tester performance reports.

There are 27 successful order-opening records, four OrderSend error 132 records, and two error 130 records. No trade closure or realised-profit records were found. Stop modifications and initial TP/SL levels are not evidence of realised outcomes. Zero logged openings is not proof of zero positions or zero profit.

No best-performing timeframe can be determined for any pair from these files. Match a complete MT4 account-history CSV to trade_timeframe_mapping.csv by ticket to obtain outcomes. magic_number_history.csv preserves settings changes; use symbol plus magic and account context, not magic alone, for additional trades. Timestamps are log timestamps, not independently verified execution timestamps.

Compare profit + swap + commission over a common period, with trade counts and drawdown. Lot sizes and configuration changes must be considered. Open-position losses are absent from a closed-history export, and closed-trade drawdown does not measure intratrade equity drawdown.

## Trade history now analysed

The subsequently supplied 16-trade history has been matched to the logs. See [performance_report.md](performance_report.md) for results and limitations, [performance_by_pair_timeframe.csv](performance_by_pair_timeframe.csv) for metrics, and [matched_closed_trades.csv](matched_closed_trades.csv) for the trade audit. The earlier statements above describe the logs alone.
