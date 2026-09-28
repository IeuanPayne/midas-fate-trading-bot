# PB-EMA Grid Channel (MT4)

Companion channel indicator for `PB_EMA_MT4_EA_Grid.mq4`.

Copy `PB_EMA_MT4_Grid_Channel.mq4` into the VPS terminal's **File → Open Data Folder → MQL4 → Indicators**. Open it in MetaEditor and compile with **F7**. Refresh Indicators in Navigator, then attach it to the same symbol and timeframe as the Grid EA. Remove the old channel indicator if its lines overlap.

Match these indicator inputs to the running EA's Inputs tab; the indicator cannot read the EA's settings automatically:

| Input | Default |
|---|---:|
| AnchorEmaLen | 200 |
| SpecPipSize | 0.1 |
| BiasChangeMinPipsLong / Short | 40 / 40 |
| SpecMinConfirmPipsLong / Short | 50 / 50 |

- **Blue solid:** EMA of highs.
- **Orange solid:** EMA of closes.
- **Green/red dashed:** upward/downward bias thresholds. The EA requires a closed candle strictly beyond the corresponding line. Enabled by default; hide with `ShowBiasLevels=false`.
- **Green/red dotted:** bullish/bearish confirmation thresholds. Enable with `ShowConfirmationLevels=true`. The EA checks the high/low against these only when the corresponding setup is pending and its waiting-bar condition is met.

With defaults, bias guides are 4.0 price units beyond the channel and confirmation guides are 5.0 units beyond it. Both use the EA's max/min of its two EMAs. Current-bar lines update on ticks; inspect a closed bar's own guide values when assessing its close. Values are available in the Data Window (Ctrl+D).

The EMA guides are thresholds, not predicted trade signals. Crossing a guide alone does not mean the EA will enter: its bias transitions, confirmation, retest, cooldown and position checks still apply. The second-entry trigger is measured from the first trade's actual fill price, not from an EMA, so it is not one of these channel lines.

Verification in MT4: compare the two solid lines with built-in Moving Averages using EMA, period 200, shift 0, applied to High and Close. With default inputs, check that dashed guides are 4.0 outside the channel and dotted guides are 5.0 outside. Check both the current bar and a closed bar in the Data Window. Native MetaEditor compilation and chart rendering must be verified on the VPS.


## Executed entries and second-entry reference

Trade markers refresh every two seconds:

- **Green entry arrows:** actual first entries (`MagicNumber`).
- **Magenta entry arrows:** actual second entries (`MagicNumber + 1`).
- Arrow direction distinguishes buys and sells. Hover for first/second entry, ticket, fill price and opening time. Multiple fills in one candle are separate objects; identical fills can overlap.
- **Silver dash-dot line:** second-entry reference while each first position remains open. For a buy: entry minus `SecondEntryTriggerPips * SpecPipSize`, tested against Bid. For a sell: entry plus that distance, tested against Ask. The usual chart shows Bid, so allow for spread when reading sell thresholds.

Match `MagicNumber` (default 20260960) and `SecondEntryTriggerPips` (default 50) to the EA. `ShowTradeEntries`, `ShowClosedTradeEntries` and `ShowSecondEntryTrigger` control these overlays. Closed entries require loaded Account History; choose **All History** to include older trades.

The trigger is a reference level, not an eligibility indicator. It remains while the first trade is open even if a second entry has already been used; the EA's duplicate guards, existing orders and broker restrictions still apply. It disappears when the first trade closes.

Orders do not record the originating chart timeframe. Markers show all matching symbol/magic trades, including ones opened from other timeframes using the same MagicNumber. They do not claim that the currently viewed timeframe generated those trades. The indicator places no orders and does not alter EA lock variables.

In MT4, compare arrow tooltips with Trade/Account History, confirm first versus second colours, and verify the reference level disappears after the parent trade closes. Removing the indicator removes only its own objects.
