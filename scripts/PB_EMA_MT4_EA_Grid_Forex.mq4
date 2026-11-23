#property strict
#property description "PB-EMA '200 Channel Retest (Spec v2)' EA variant - forex defaults (GBPJPY/CHFJPY/GBPUSD/AUDUSD/AUDNZD/EURGBP/EURAUD/USDCAD/GBPAUD/AUDCAD/USDCHF/EURNZD/CADCHF etc). Identical logic to PB_EMA_MT4_EA_Grid.mq4, only SpecPipSize/MagicNumber defaults differ - separate file so gold and forex defaults don't collide."

input int    AnchorEmaLen         = 200;
input double SpecMinConfirmPipsLong  = 50.0; // BULL breakout confirm distance - governs buy signal quality only
input double SpecMinConfirmPipsShort = 50.0; // BEAR breakout confirm distance - governs sell signal quality only
input double BiasChangeMinPipsLong   = 40.0;  // close must be this far ABOVE the channel to flip bias to ABOVE (feeds buy signals only)
input double BiasChangeMinPipsShort  = 40.0;  // close must be this far BELOW the channel to flip bias to BELOW (feeds sell signals only)
input double SpecPipSize          = 0.0001; // 0.0001 for most FX majors (GBPUSD/AUDUSD/AUDNZD/EURGBP/EURAUD/USDCAD/GBPAUD/AUDCAD/USDCHF/EURNZD/CADCHF); set to 0.01 for JPY pairs (GBPJPY/CHFJPY) when attaching
input bool   SpecEntryOnTouch     = true;
input int    SpecRetestExpiryBars = 0;   // 0 = off
input int    AlertCooldownMinutes = 15;  // 0 = off

input int    MagicNumber          = 20260970; // 2nd-entry orders use MagicNumber+1 (20260971) - deliberately different from the XAUUSD EA files' magic numbers
input double LotPer1000Balance    = 0.02;  // lots per 1000 account balance; ignored if FixedLot > 0
input double FixedLot             = 0.0;   // > 0 overrides balance-based sizing
input double StopLossPips         = 80.0;
input double TakeProfitPips       = 110.0;
input double BreakEvenTriggerPips = 50.0;  // favorable move required before the 1st entry's SL moves to break-even
input double BreakEvenOffsetPips  = 4.0;   // SL is set this far beyond entry once triggered (also the trailing-stop floor, shared by both entries)
input bool   UseTrailingStop      = false;  // false = single-stage break-even only, never moves again (shared by both entries)
input double TrailingStopPips     = 15.0;  // once triggered, SL trails this far behind the current price (shared by both entries)

input double SecondEntryTriggerPips     = 50.0;  // adverse move from the 1st entry's own open price that triggers adding the 2nd entry
input double SecondEntryTrailTriggerPips = 90.0; // favorable move (from the 2nd entry's own open price) required before ITS SL starts trailing/break-even

input int    Slippage             = 5;
input bool   DebugLog             = false; // prints specArmedRetest/specTop/specBot after every confirmed bar
input bool   SignalDiagnostics    = false; // logs entry gates and live retest comparisons once per bar/state change
input int    HistoryBarsToScan    = 5000;  // bars replayed on attach to establish the true bias/arm state instead of starting blank
input bool   AvoidWeekendGap      = false; // false = no behavior change; true = flatten open positions and block new entries ahead of the weekly close
input int    WeekendFlattenDay    = 5;     // day of week to start flattening (MQL4 DayOfWeek(): 0=Sunday...6=Saturday, 5=Friday)
input int    WeekendFlattenHour   = 20;    // server-time hour on WeekendFlattenDay to start flattening/blocking (0-23) - tune to your broker's actual weekly close time
input int    StaleQuoteSeconds    = 120;   // no fresh tick within this many seconds = treat the market as closed/frozen and hold off on new orders
input int    RetryIntervalSeconds = 5;     // wait before retrying after a temporary trade rejection

string   specLastOuterState  = "IN_CHANNEL";
string   specArmedRetest     = "NONE";
int      specBarsSinceArm    = 0;
double   specTop             = 0.0;
double   specBot             = 0.0;
double   specMinConfirmDistLong  = 0.0;
double   specMinConfirmDistShort = 0.0;
double   biasChangeMinDistLong   = 0.0;
double   biasChangeMinDistShort  = 0.0;
// Identifies the current arm cycle so a signal can fire at most once per cycle,
// same generation-counter fix applied to the Pine script version of this logic.
int      specArmGeneration   = 0;
int      specFiredGeneration = -1;
bool     specTouchFiredThisBar = false;
datetime lastBarTime          = 0;
datetime lastAlertTime         = 0;
datetime lastRetryableFailureTime = 0;
datetime lastSignalDiagnosticBar = 0;
string   lastSignalDiagnosticState = "";
bool     signalDiagnosticsReady = false;

void SignalDiagnostic(string reason, double touchTop, double touchBot)
{
   if (!SignalDiagnostics || !signalDiagnosticsReady)
      return;

   datetime barTime = Time[0];
   if (barTime == lastSignalDiagnosticBar && reason == lastSignalDiagnosticState)
      return;

   datetime lastQuoteTime = (datetime)MarketInfo(Symbol(), MODE_TIME);
   int quoteAgeSeconds = (lastQuoteTime > 0) ? (int)(TimeCurrent() - lastQuoteTime) : -1;
   bool inCooldown = AlertCooldownMinutes > 0 && lastAlertTime > 0 &&
                     (TimeCurrent() - lastAlertTime) < AlertCooldownMinutes * 60;
   Print("PB-EMA EA signal diagnostic: ", reason,
         " armed=", specArmedRetest,
         " firedThisBar=", specTouchFiredThisBar,
         " generation=", specArmGeneration,
         " firedGeneration=", specFiredGeneration,
         " cooldown=", inCooldown,
         " tradeAllowed=", IsTradeAllowed(),
         " symbolTradeAllowed=", (int)MarketInfo(Symbol(), MODE_TRADEALLOWED),
         " quoteAgeSec=", quoteAgeSeconds,
         " bid=", DoubleToString(Bid, Digits),
         " touchTop=", DoubleToString(touchTop, Digits),
         " touchBot=", DoubleToString(touchBot, Digits));
   lastSignalDiagnosticBar = barTime;
   lastSignalDiagnosticState = reason;
}

int OnInit()
{
   specMinConfirmDistLong  = SpecMinConfirmPipsLong * SpecPipSize;
   specMinConfirmDistShort = SpecMinConfirmPipsShort * SpecPipSize;
   biasChangeMinDistLong   = BiasChangeMinPipsLong * SpecPipSize;
   biasChangeMinDistShort  = BiasChangeMinPipsShort * SpecPipSize;
   // Makes it unambiguous from the Journal alone which of the logged-in accounts this is trading.
   Print("PB-EMA EA (forex grid variant): attached to account ", AccountNumber(), " (", AccountName(), ") on server ", AccountServer());

   // Replays closed history so bias/arm state reflects reality instead of starting
   // blank - without this, attaching mid-trend leaves armed=NONE forever because
   // the very first transition (from the placeholder "IN_CHANNEL") is a no-op.
   int barsToScan = MathMin(Bars - 2, HistoryBarsToScan);
   for (int bar = barsToScan; bar >= 1; bar--)
   {
      if (bar + 1 < Bars)
      {
         ProcessConfirmedBar(bar + 1);
         specTouchFiredThisBar = false;
      }
      CheckTouchAndFire(bar, false); // false = never place trades for historical touches
   }
   lastBarTime = Time[0];
   signalDiagnosticsReady = true;
   Print("PB-EMA EA (forex grid variant): backfilled ", barsToScan, " bars - bias=", specLastOuterState,
         " armed=", specArmedRetest, " barsSinceArm=", specBarsSinceArm);

   return (INIT_SUCCEEDED);
}

void OnTick()
{
   if (Time[0] != lastBarTime)
   {
      // Bar[1] just closed (bar[0] is the newly forming one) - this is the MT4
      // equivalent of Pine's `if barstate.isconfirmed` block.
      ProcessConfirmedBar(1);
      lastBarTime = Time[0];
      specTouchFiredThisBar = false;
   }

   if (InWeekendGapWindow())
   {
      FlattenAllPositions(); // force-close ahead of the weekly close instead of holding a position through the gap
   }
   else
   {
      CheckTouchAndFire(0, true); // 0 = live/current forming bar, true = allowed to place real trades
      ManageSecondEntry();
   }
   ManageOpenPositions();
}

bool MarketIsOpenForTrading()
{
   if (MarketInfo(Symbol(), MODE_TRADEALLOWED) == 0)
      return false;
   datetime lastQuoteTime = (datetime)MarketInfo(Symbol(), MODE_TIME);
   if (lastQuoteTime <= 0)
      return true;
   return (TimeCurrent() - lastQuoteTime) <= StaleQuoteSeconds;
}

// True from WeekendFlattenHour on WeekendFlattenDay through the rest of the week (covers Fri evening + Saturday for a Friday setting).
bool InWeekendGapWindow()
{
   if (!AvoidWeekendGap)
      return false;
   int dow = DayOfWeek();
   if (dow == WeekendFlattenDay && Hour() >= WeekendFlattenHour)
      return true;
   return dow > WeekendFlattenDay;
}

void FlattenAllPositions()
{
   for (int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if (OrderSymbol() != Symbol())
         continue;
      if (OrderMagicNumber() != MagicNumber && OrderMagicNumber() != SecondEntryMagicNumber())
         continue;
      if (OrderType() != OP_BUY && OrderType() != OP_SELL)
         continue;

      double closePrice = (OrderType() == OP_BUY) ? Bid : Ask;
      ResetLastError();
      bool ok = OrderClose(OrderTicket(), OrderLots(), closePrice, Slippage, clrGray);
      if (!ok)
         Print("PB-EMA EA: weekend-gap flatten OrderClose failed, error ", GetLastError(), " ticket=", OrderTicket());
      else
         Print("PB-EMA EA: weekend-gap flatten closed ticket=", OrderTicket());
   }
}

void ProcessConfirmedBar(int shift)
{
   double anchorHigh  = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, shift);
   double anchorClose = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, shift);
   specTop = MathMax(anchorHigh, anchorClose);
   specBot = MathMin(anchorHigh, anchorClose);

   // Bias only flips once a bar closes BiasChangeMinPipsLong/Short beyond the channel,
   // not merely beyond it - this is separate from specMinConfirmDistLong/Short below,
   // which gate the later breakout-confirm step once already armed.
   string specState = "IN_CHANNEL";
   if (Close[shift] > specTop + biasChangeMinDistLong)
      specState = "ABOVE";
   else if (Close[shift] < specBot - biasChangeMinDistShort)
      specState = "BELOW";

   if (specState != "IN_CHANNEL" && specState != specLastOuterState)
   {
      if (specLastOuterState == "BELOW" && specState == "ABOVE")
      {
         specArmedRetest = "PENDING_BULL";
         specBarsSinceArm = 0;
         specArmGeneration++;
      }
      else if (specLastOuterState == "ABOVE" && specState == "BELOW")
      {
         specArmedRetest = "PENDING_BEAR";
         specBarsSinceArm = 0;
         specArmGeneration++;
      }
      specLastOuterState = specState;
   }

   if (specArmedRetest == "PENDING_BULL")
   {
      // Require a bar to have passed since arming so the same candle can't both arm and confirm.
      if (specBarsSinceArm >= 1 && High[shift] >= specTop + specMinConfirmDistLong)
         specArmedRetest = "BULL";
      specBarsSinceArm++;
   }
   else if (specArmedRetest == "PENDING_BEAR")
   {
      if (specBarsSinceArm >= 1 && Low[shift] <= specBot - specMinConfirmDistShort)
         specArmedRetest = "BEAR";
      specBarsSinceArm++;
   }
   else if (specArmedRetest != "NONE")
   {
      specBarsSinceArm++;
   }

   if (SpecRetestExpiryBars > 0 && specArmedRetest != "NONE" && specBarsSinceArm > SpecRetestExpiryBars)
   {
      specArmedRetest = "NONE";
      specBarsSinceArm = 0;
   }

   // Disarm the cycle that just fired now its bar has closed, so the next candle
   // can't re-touch the same already-consumed retest zone.
   if (specTouchFiredThisBar)
   {
      specArmedRetest = "NONE";
      specBarsSinceArm = 0;
   }

   if (DebugLog)
      Print("PB-EMA EA debug: shift=", shift, " bias=", specLastOuterState, " armed=", specArmedRetest,
            " barsSinceArm=", specBarsSinceArm, " specTop=", specTop, " specBot=", specBot,
            " lastClose=", Close[shift], " lastHigh=", High[shift], " lastLow=", Low[shift]);
}

void CheckTouchAndFire(int shift, bool allowTrade)
{
   bool inCooldown = allowTrade && AlertCooldownMinutes > 0 && lastAlertTime > 0 &&
                     (TimeCurrent() - lastAlertTime) < AlertCooldownMinutes * 60;
   if (specTouchFiredThisBar)
   {
      SignalDiagnostic("blocked:fired_this_bar", 0, 0);
      return;
   }
   if (inCooldown)
   {
      SignalDiagnostic("blocked:cooldown", 0, 0);
      return;
   }
   if (specFiredGeneration == specArmGeneration)
   {
      SignalDiagnostic("blocked:generation_already_fired", 0, 0);
      return;
   }
   if (allowTrade && !MarketIsOpenForTrading())
   {
      SignalDiagnostic("blocked:market_or_quote_unavailable", 0, 0);
      return;
   }
   if (allowTrade && lastRetryableFailureTime > 0 &&
       (TimeCurrent() - lastRetryableFailureTime) < RetryIntervalSeconds)
   {
      SignalDiagnostic("blocked:retry_wait", 0, 0);
      return;
   }

   // Retest must use the EMA channel for the bar being checked. For shift 0 this
   // recalculates the 200 EMA channel on every tick, so the live entry is based
   // on the current visible EMA rather than the frozen channel from bar[1].
   double touchAnchorHigh  = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, shift);
   double touchAnchorClose = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, shift);
   double touchTop          = MathMax(touchAnchorHigh, touchAnchorClose);
   double touchBot          = MathMin(touchAnchorHigh, touchAnchorClose);

   if (specArmedRetest == "BULL")
   {
      // Bullish price is above the channel and retests downward: first contact is
      // the upper edge of the live EMA channel. On live ticks, Bid is the chart price.
      bool touched = allowTrade ? (Bid <= touchTop) : (Low[shift] <= touchTop);
      bool valid = SpecEntryOnTouch ? touched : (touched && Close[shift] >= touchTop);
      SignalDiagnostic(valid ? "buy_touch_met" : "buy_waiting_for_touch", touchTop, touchBot);
      if (valid)
         FireSignal("buy", allowTrade);
   }
   else if (specArmedRetest == "BEAR")
   {
      // Bearish price is below the channel and retests upward: first contact is
      // the lower edge of the live EMA channel.
      bool touched = allowTrade ? (Bid >= touchBot) : (High[shift] >= touchBot);
      bool valid = SpecEntryOnTouch ? touched : (touched && Close[shift] <= touchBot);
      SignalDiagnostic(valid ? "sell_touch_met" : "sell_waiting_for_touch", touchTop, touchBot);
      if (valid)
         FireSignal("sell", allowTrade);
   }
   else
   {
      SignalDiagnostic("not_armed_for_retest", touchTop, touchBot);
   }
}

void FireSignal(string side, bool allowTrade)
{
   if (!allowTrade)
   {
      specTouchFiredThisBar = true;
      specFiredGeneration = specArmGeneration;
      return; // historical replay - update state only, never place a real trade
   }
   if (!PlaceTrade(side))
   {
      lastRetryableFailureTime = TimeCurrent();
      return;
   }
   specTouchFiredThisBar = true;
   specFiredGeneration = specArmGeneration;
   lastAlertTime = TimeCurrent();
}

bool PositionOpenForThisEA()
{
   for (int i = 0; i < OrdersTotal(); i++)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if (OrderMagicNumber() == MagicNumber && OrderSymbol() == Symbol() &&
          (OrderType() == OP_BUY || OrderType() == OP_SELL))
         return true;
   }
   return false;
}

double CalculateLotSize()
{
   double lots = (FixedLot > 0) ? FixedLot : (AccountBalance() / 1000.0) * LotPer1000Balance;

   double minLot  = MarketInfo(Symbol(), MODE_MINLOT);
   double maxLot  = MarketInfo(Symbol(), MODE_MAXLOT);
   double lotStep = MarketInfo(Symbol(), MODE_LOTSTEP);
   if (lotStep > 0)
      lots = MathFloor(lots / lotStep) * lotStep;
   lots = MathMax(minLot, MathMin(maxLot, lots));
   return lots;
}

bool PlaceTrade(string side)
{
   // One position per magic+symbol at a time - a fresh touch never stacks onto an existing trade.
   if (PositionOpenForThisEA())
   {
      Print("PB-EMA EA: skip ", side, " signal - a position is already open for magic ", MagicNumber);
      return true;
   }

   double lots = CalculateLotSize();
   if (lots <= 0)
   {
      Print("PB-EMA EA: skip ", side, " signal - computed lot size is 0");
      return true;
   }

   int    orderType;
   double price, sl, tp;
   if (side == "buy")
   {
      orderType = OP_BUY;
      price = Ask;
      sl = price - StopLossPips * SpecPipSize;
      tp = price + TakeProfitPips * SpecPipSize;
   }
   else
   {
      orderType = OP_SELL;
      price = Bid;
      sl = price + StopLossPips * SpecPipSize;
      tp = price - TakeProfitPips * SpecPipSize;
   }

   ResetLastError();
   int ticket = OrderSend(Symbol(), orderType, lots, price, Slippage, sl, tp,
                          "pb-ema-spec-v2", MagicNumber, 0, side == "buy" ? clrLime : clrRed);
   if (ticket < 0)
   {
      int error = GetLastError();
      bool retryable = (error == 132 || error == 133 || error == 136 || error == 137 || error == 138);
      Print("PB-EMA EA: OrderSend failed, error ", error, " side=", side, " lots=", lots, " price=", price,
            " retrying=", retryable);
      return !retryable;
   }
   Print("PB-EMA EA: opened ", side, " ticket=", ticket, " lots=", lots, " price=", price, " sl=", sl, " tp=", tp);
   return true;
}

int SecondEntryMagicNumber()
{
   return MagicNumber + 1;
}

bool OrderExistsForMagic(int magic)
{
   for (int i = 0; i < OrdersTotal(); i++)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if (OrderMagicNumber() == magic && OrderSymbol() == Symbol() &&
          (OrderType() == OP_BUY || OrderType() == OP_SELL))
         return true;
   }
   return false;
}

// Adds one averaging entry, same direction as the 1st entry, once price has moved
// SecondEntryTriggerPips against the 1st entry's own open price. Only ever one 2nd
// entry per open 1st-entry position (checked via SecondEntryMagicNumber() below) -
// note this is a simplification: if a previous cycle's 2nd entry is still open
// (left running independently per design) when a new 1st-entry cycle begins, the
// new cycle won't get its own 2nd entry until the old one closes.
void ManageSecondEntry()
{
   if (SecondEntryTriggerPips <= 0)
      return;
   if (OrderExistsForMagic(SecondEntryMagicNumber()))
      return;

   for (int i = 0; i < OrdersTotal(); i++)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if (OrderMagicNumber() != MagicNumber || OrderSymbol() != Symbol())
         continue;
      if (OrderType() != OP_BUY && OrderType() != OP_SELL)
         continue;

      double entry = OrderOpenPrice();
      double markPrice = (OrderType() == OP_BUY) ? Bid : Ask;
      double adverseMove = (OrderType() == OP_BUY) ? (entry - markPrice) : (markPrice - entry);
      if (adverseMove < SecondEntryTriggerPips * SpecPipSize)
         continue;

      // Share the exact same SL/TP PRICE as the 1st entry (not the same pip distance) -
      // since the 2nd entry opens further away, this naturally works out to a tighter
      // effective SL and a wider effective TP measured from its own open price.
      OpenSecondEntry(OrderType() == OP_BUY ? "buy" : "sell", OrderStopLoss(), OrderTakeProfit());
      return; // only one 1st-entry position can ever be open at a time
   }
}

void OpenSecondEntry(string side, double firstEntrySl, double firstEntryTp)
{
   double lots = CalculateLotSize();
   if (lots <= 0)
   {
      Print("PB-EMA EA: skip 2nd-entry ", side, " - computed lot size is 0");
      return;
   }

   int    orderType = (side == "buy") ? OP_BUY : OP_SELL;
   double price      = (side == "buy") ? Ask : Bid;
   double sl = firstEntrySl;
   double tp = firstEntryTp;

   ResetLastError();
   int ticket = OrderSend(Symbol(), orderType, lots, price, Slippage, sl, tp,
                          "pb-ema-2nd-entry", SecondEntryMagicNumber(), 0, side == "buy" ? clrLime : clrRed);
   if (ticket < 0)
      Print("PB-EMA EA: 2nd-entry OrderSend failed, error ", GetLastError(), " side=", side, " lots=", lots, " price=", price);
   else
      Print("PB-EMA EA: opened 2nd-entry ", side, " ticket=", ticket, " lots=", lots, " price=", price, " sl=", sl, " tp=", tp);
}

// Moves SL to entry +/- BreakEvenOffsetPips once price has moved far enough in favor,
// mirroring _maybe_apply_break_even_stop() in trading_bot/mt5_execution.py. The 1st
// entry triggers at BreakEvenTriggerPips, the 2nd entry triggers separately at
// SecondEntryTrailTriggerPips - both then share the same UseTrailingStop/
// TrailingStopPips/BreakEvenOffsetPips behavior once triggered.
void ManageOpenPositions()
{
   double offsetDist = BreakEvenOffsetPips * SpecPipSize;
   double trailDist  = TrailingStopPips * SpecPipSize;
   int    secondMagic = SecondEntryMagicNumber();

   for (int i = 0; i < OrdersTotal(); i++)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if (OrderSymbol() != Symbol())
         continue;
      if (OrderType() != OP_BUY && OrderType() != OP_SELL)
         continue;

      bool isFirstEntry  = (OrderMagicNumber() == MagicNumber);
      bool isSecondEntry = (OrderMagicNumber() == secondMagic);
      if (!isFirstEntry && !isSecondEntry)
         continue;

      double triggerDist = isFirstEntry ? (BreakEvenTriggerPips * SpecPipSize) : (SecondEntryTrailTriggerPips * SpecPipSize);
      if (triggerDist <= 0)
         continue;

      double entry = OrderOpenPrice();
      double currentSl = OrderStopLoss();
      double markPrice = (OrderType() == OP_BUY) ? Bid : Ask;
      double favorableMove = (OrderType() == OP_BUY) ? (markPrice - entry) : (entry - markPrice);
      if (favorableMove < triggerDist)
         continue;

      double desiredSl;
      if (UseTrailingStop)
      {
         // Recomputed from the current price every tick (not a stored peak) so the
         // "more protective" check below naturally ratchets it forward and never
         // gives it back - the standard MQL4 trailing-stop technique.
         double trailSl = (OrderType() == OP_BUY) ? (markPrice - trailDist) : (markPrice + trailDist);
         desiredSl = (OrderType() == OP_BUY) ? MathMax(entry + offsetDist, trailSl)
                                              : MathMin(entry - offsetDist, trailSl);
      }
      else
      {
         desiredSl = (OrderType() == OP_BUY) ? (entry + offsetDist) : (entry - offsetDist);
      }

      bool moreProtective = (OrderType() == OP_BUY) ? (currentSl <= 0 || desiredSl > currentSl)
                                                     : (currentSl <= 0 || desiredSl < currentSl);
      if (!moreProtective)
         continue;

      ResetLastError();
      bool ok = OrderModify(OrderTicket(), entry, desiredSl, OrderTakeProfit(), 0, clrBlue);
      if (!ok)
         Print("PB-EMA EA: break-even OrderModify failed, error ", GetLastError(), " ticket=", OrderTicket());
      else
         Print("PB-EMA EA: break-even applied ticket=", OrderTicket(), " new_sl=", desiredSl);
   }
}
