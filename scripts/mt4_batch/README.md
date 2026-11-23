# MT4 batch backtests

126 tests: PB_EMA_MT4_EA, PB_EMA_MT4_EA_Grid and PB_EMA_MT4_EA_Grid_Forex; the 14 symbols shown in the default list, including broker-specific `.s` suffixes; M5/M15/M30; 2025.09.27–2026.09.27. Each uses Every tick, no optimization and no visual mode.

## Status and assumptions

Prepared automation, not executed backtests. Draft presets use each source file's defaults, with correct Forex pip size and fixed 0.30 lots per entry. Grid positions can therefore have greater total exposure than the single-entry EA. The two grid sources currently have different second-entry logic. Source snapshots and SHA-256 hashes are included so the tested version is identifiable.

Draft configs contain REQUIRED spreads and the runner refuses to run them. Supply a JSON object mapping all selected six-letter base pairs to positive fixed spreads in **broker points**, not pips; suffixes such as `.s` are not included in spread keys. The included `spreads_30_points.json` is a 30-point baseline, not a broker guarantee; verify each value and quote digits with your broker before running. Do not use a changing current spread for comparisons. This is a fixed-spread baseline, not historical variable-spread simulation.

Generate from the repository on Mac or Windows with Python 3:

```sh
python3 scripts/mt4_batch/prepare.py /tmp/fx-batch --spreads scripts/mt4_batch/spreads_30_points.json --fixed-lot 0.30
```

The default list is `GBPUSD,AUDUSD,USDCAD,EURUSD,EURGBP.s,EURAUD.s,GBPAUD.s,EURNZD.s,AUDNZD.s,USDCHF,USDJPY,CADCHF.s,AUDCAD.s,AUDJPY.s`. To change it, pass the exact broker symbols with `--pairs`, for example `--pairs EURUSD,GBPUSD.s,USDJPY`; provide spread entries keyed by base pair (`EURUSD`, `GBPUSD`, `USDJPY`). Use `--suffix .a` only when every selected symbol shares that suffix. Destination must be new. Omitting `--spreads` produces a reviewable draft only.

## Windows VPS execution

1. Use a separate MT4 installation in a writable directory, e.g. C:\MT4Backtest. Launch terminal.exe /portable. Do not use the installation managing live trades: the batch closes its terminal after every test.
2. Connect that terminal to the required broker, select English, leave live AutoTrading disabled, and load M1 history for every selected symbol through the full test period, plus pre-period warm-up bars. The Every tick model needs lower-timeframe history; a report with 0 bars/ticks or `n/a` modelling quality is an empty, invalid test. Set MT4's chart-history limits high enough and confirm the exact broker symbol names exist.
3. Copy the three files from this batch's experts folder into its MQL4\Experts directory. Compile each in MetaEditor and verify zero errors. Do not reuse older EX4 files from the live installation.
4. In Strategy Tester, configure each EA's Testing tab consistently: suggested baseline 10,000 USD, Long & Short; use the same broker account leverage. These settings are persisted per EA by MT4 and are NOT documented startup-config keys. Run a small manual test of each EA to persist settings, then close MT4. Verify report deposit/currency and actual lot sizes.
5. Create an empty BATCH_TEST_ONLY.txt in C:\MT4Backtest after completing this dedicated setup.
6. Run a smoke test from PowerShell:

```powershell
.\run.ps1 -Terminal 'C:\MT4Backtest\terminal.exe' -Limit 1
```

7. Inspect its report and tester logs: intended EA/inputs, dates, Every tick, fixed spread, initial deposit, modelling quality, mismatched chart errors, and rejected orders. A generated report alone does not prove a valid test. Once satisfied, run the remaining tests:

```powershell
.\run.ps1 -Terminal 'C:\MT4Backtest\terminal.exe' -StartIndex 1 -Limit 125
```

The runner stops on a missing report or timeout, leaves timed-out processes for inspection, refuses to overwrite reports, and copies reports/graphs/logs into reports/. Resume using the zero-based next index in manifest.csv. completed.csv records reports produced, not validated tests. This PowerShell runner has not yet been exercised against an installed Windows MT4 terminal.

## Mac

Desktop MT4 is now installed at /Applications/MetaTrader 4.app. Its Wine prefix is ~/Library/Application Support/net.metaquotes.wine.metatrader4; the terminal is inside drive_c/Program Files (x86)/MetaTrader 4. The earlier mobile app has been replaced.

Use run_mac.py with a dedicated portable desktop terminal installation. Follow the same compilation, broker login, data preparation, Testing-tab settings and BATCH_TEST_ONLY.txt steps as Windows. Close desktop terminal processes before running. This launcher uses the installed Wine prefix and does not configure accounts or download historical data automatically.

```sh
python3 scripts/mt4_batch/run_mac.py /path/to/generated-batch --terminal '/path/to/dedicated/terminal.exe' --limit 1
```

After validating the first report and tester logs, resume with --start 1 --limit 125. Draft batches with REQUIRED spreads are intentionally blocked. The launcher is prepared but has not yet completed a real MT4 test; first-run data quality and report validation are required.

Official installer details: https://www.metatrader4.com/en/trading-platform/help/userguide/install_mac

## Results review

Return reports/ and completed.csv for comparison of all 126 runs. Compare net profit, profit factor, trade count, drawdown and data coverage within each EA/pair before comparing strategies. Check costs and data quality, and retain rejected/partial tests as failed results rather than ranking them. A full year of M1 history is not guaranteed by a date request. MT4 Every tick normally models ticks from available lower-timeframe data; it does not imply historical real ticks. More than 5,000 M30 warm-up bars may be needed before the start date for the EA initialization scan.

MT4 startup documentation: https://www.metatrader4.com/en/trading-platform/help/service/start_conf_file . Deposit and other Testing-tab settings come from the terminal's saved tester settings; presets specify EA inputs only.
