#property strict
#property description "PB-EMA '200 Channel Retest (Spec v2)' EA variant (fork of PB_EMA_MT4_EA_Grid.mq4) FOR TESTING ONLY: allows the bias-flip close and the breakout-confirm wick to occur on the same candle instead of requiring a later bar."

input int    AnchorEmaLen         = 200;
input double SpecMinConfirmPipsLong  = 120.0; // BULL breakout confirm distance - governs buy signal quality only
input double SpecMinConfirmPipsShort = 120.0; // BEAR breakout confirm distance - governs sell signal quality only
input double BiasChangeMinPipsLong   = 100.0;  // close must be this far ABOVE the channel to flip bias to ABOVE (feeds buy signals only)
input double BiasChangeMinPipsShort  = 100.0;  // close must be this far BELOW the channel to flip bias to BELOW (feeds sell signals only)
input double SpecPipSize          = 0.1;
input bool   SpecEntryOnTouch     = true;
input int    SpecRetestExpiryBars = 0;   // 0 = off
input int    AlertCooldownMinutes = 15;  // 0 = off

input int    MagicNumber          = 20260960; // NOTE: matches PB_EMA_MT4_EA_Grid.mq4's default - do not run both on the same account/symbol at once
input double LotPer1000Balance    = 0.01;  // lots per 1000 account balance; ignored if FixedLot > 0
input double FixedLot             = 0.0;   // > 0 overrides balance-based sizing
input double StopLossPips         = 100.0;
input double TakeProfitPips       = 100.0;
input double BreakEvenTriggerPips = 70.0;  // favorable move required before the 1st entry's SL moves to break-even
input double BreakEvenOffsetPips  = 4.0;   // SL is set this far beyond entry once triggered (also the trailing-stop floor, shared by both entries)
input bool   UseTrailingStop      = false;  // false = single-stage break-even only, never moves again (shared by both entries)
input double TrailingStopPips     = 15.0;  // once triggered, SL trails this far behind the current price (shared by both entries)

input double SecondEntryTriggerPips     = 50.0;  // adverse move from the 1st entry's own open price that triggers adding the 2nd entry
input double SecondEntryStopLossPips    = 100.0; // stop distance from the 2nd entry's own order price
input double SecondEntryTakeProfitPips  = 100.0; // target distance from the 2nd entry's own order price
input double SecondEntryTrailTriggerPips = 90.0; // favorable move (from the 2nd entry's own open price) required before ITS SL starts trailing/break-even

input int    Slippage             = 5;
input bool   DebugLog             = true; // prints specArmedRetest/specTop/specBot after every confirmed bar
input int    HistoryBarsToScan    = 5000;  // bars replayed on attach to establish the true bias/arm state instead of starting blank
input bool   AvoidWeekendGap      = false; // false = no behavior change; true = flatten open positions and block new entries ahead of the weekly close
input int    WeekendFlattenDay    = 5;     // day of week to start flattening (MQL4 DayOfWeek(): 0=Sunday...6=Saturday, 5=Friday)
input int    WeekendFlattenHour   = 20;    // server-time hour on WeekendFlattenDay to start flattening/blocking (0-23) - tune to your broker's actual weekly close time
input int    StaleQuoteSeconds    = 120;   // no fresh tick within this many seconds = treat the market as closed/frozen and hold off on new orders
input int    RetryIntervalSeconds = 5;     // how long to wait before retrying a signal after a market-closed/trade-disabled rejection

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
// Quotes can resume slightly before the broker's trade session opens (e.g. a short
// daily window where ticks flow but OrderSend still rejects with "market closed") -
// this lets a rejected signal retry instead of being silently lost for the whole arm cycle.
datetime lastRetryableFailureTime = 0;

int OnInit()
{
   specMinConfirmDistLong  = SpecMinConfirmPipsLong * SpecPipSize;
   specMinConfirmDistShort = SpecMinConfirmPipsShort * SpecPipSize;
   biasChangeMinDistLong   = BiasChangeMinPipsLong * SpecPipSize;
   biasChangeMinDistShort  = BiasChangeMinPipsShort * SpecPipSize;
   // Makes it unambiguous from the Journal alone which of the logged-in accounts this is trading.
   Print("PB-EMA EA (same-candle confirm test variant): attached to account ", AccountNumber(), " (", AccountName(), ") on server ", AccountServer());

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
   Print("PB-EMA EA (same-candle confirm test variant): backfilled ", barsToScan, " bars - bias=", specLastOuterState,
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

// Catches short daily quote-freeze/rollover windows (not just the weekly close) that
// OrderSend/OrderModify would otherwise reject with error 132 "Market is closed".
// MODE_TRADEALLOWED alone is unreliable - on many brokers it's a static symbol flag
// that stays true straight through a closed session, so it's combined with a
// quote-staleness check (no fresh tick in StaleQuoteSeconds = feed is frozen).
bool MarketIsOpenForTrading()
{
   if (MarketInfo(Symbol(), MODE_TRADEALLOWED) == 0)
      return false;
   datetime lastQuoteTime = (datetime)MarketInfo(Symbol(), MODE_TIME);
   if (lastQuoteTime <= 0)
      return true; // broker doesn't report MODE_TIME - fall back to the flag above only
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
      // TEST VARIANT: same candle that arms may also confirm (no specBarsSinceArm gate).
      if (High[shift] >= specTop + specMinConfirmDistLong)
         specArmedRetest = "BULL";
      specBarsSinceArm++;
   }
   else if (specArmedRetest == "PENDING_BEAR")
   {
      // TEST VARIANT: same candle that arms may also confirm (no specBarsSinceArm gate).
      if (Low[shift] <= specBot - specMinConfirmDistShort)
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
   if (specTouchFiredThisBar || inCooldown || specFiredGeneration == specArmGeneration)
      return;
   // Don't consume this touch while the market is closed/frozen - price can't move
   // during the closure, so the same retest is still valid once trading reopens.
   if (allowTrade && !MarketIsOpenForTrading())
      return;
   if (allowTrade && lastRetryableFailureTime > 0 &&
       (TimeCurrent() - lastRetryableFailureTime) < RetryIntervalSeconds)
      return;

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
      if (valid)
         FireSignal("buy", allowTrade);
   }
   else if (specArmedRetest == "BEAR")
   {
      // Bearish price is below the channel and retests upward: first contact is
      // the lower edge of the live EMA channel.
      bool touched = allowTrade ? (Bid >= touchBot) : (High[shift] >= touchBot);
      bool valid = SpecEntryOnTouch ? touched : (touched && Close[shift] <= touchBot);
      if (valid)
         FireSignal("sell", allowTrade);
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
      lastRetryableFailureTime = TimeCurrent(); // leave armed - retry on a later tick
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

// Returns true once the signal should be considered consumed (order sent, or a
// non-retryable reason to give up); false means leave it armed and retry later.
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
      // 132 market closed, 133 trade disabled, 136 off quotes, 137 broker busy, 138 requote -
      // all transient conditions worth retrying rather than abandoning the signal.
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

// Tester state is local: optimization passes must not share live terminal globals.
int testedSecondEntryParent = -1;

string SecondEntryKey(int parentTicket)
{
   return "PB2." + AccountServer() + "." + IntegerToString(AccountNumber()) +
          "." + IntegerToString(parentTicket);
}

bool SaveSecondEntryClaim(string key, int parentTicket)
{
   if (IsTesting())
   {
      testedSecondEntryParent = parentTicket;
      return true;
   }
   if (GlobalVariableSet(key, 1.0) == 0)
   {
      Print("PB-EMA EA: cannot save 2nd-entry claim, error ", GetLastError());
      return false;
   }
   GlobalVariablesFlush(); // Reserve BEFORE OrderSend, including across a restart.
   return true;
}

// Recover trades placed before this fix, or a missing/expired saved claim.
// Old comments contain no parent ticket; conservatively associate same-direction
// second entries opened during this parent's lifetime. Requires loaded history.
bool SecondEntryAlreadyUsed(int parentTicket, datetime parentTime, int parentType)
{
   string tag = "pb-ema-2nd-entry:" + IntegerToString(parentTicket) + ";";
   for (int pool = 0; pool < 2; pool++)
   {
      int count = (pool == 0) ? OrdersTotal() : OrdersHistoryTotal();
      for (int i = 0; i < count; i++)
      {
         if (!OrderSelect(i, SELECT_BY_POS, pool == 0 ? MODE_TRADES : MODE_HISTORY))
            continue;
         if (OrderSymbol() != Symbol() || OrderMagicNumber() != SecondEntryMagicNumber() ||
             OrderType() != parentType)
            continue;
         string comment = OrderComment();
         if (StringFind(comment, tag) == 0)
            return true;
         // Also covers broker-modified comments; may conservatively skip an entry.
         if (StringFind(comment, "pb-ema-2nd-entry:") != 0 && OrderOpenTime() >= parentTime)
            return true;
      }
   }
   return false;
}

// Called only while holding this parent's terminal-wide lock.
void ManageSecondEntryForParent(int parentTicket, string key)
{
   if (IsTesting())
   {
      if (testedSecondEntryParent == parentTicket)
         return;
   }
   else if (GlobalVariableCheck(key) && GlobalVariableGet(key) != 0.0)
      return;

   if (!OrderSelect(parentTicket, SELECT_BY_TICKET) || OrderCloseTime() != 0)
      return;
   int parentType = OrderType();
   datetime parentTime = OrderOpenTime();
   if (SecondEntryAlreadyUsed(parentTicket, parentTime, parentType))
   {
      SaveSecondEntryClaim(key, parentTicket);
      return;
   }
   // Preserve the existing rule that an older cycle's open second entry blocks
   // another second entry. Scanning orders changes MT4's selected order.
   if (OrderExistsForMagic(SecondEntryMagicNumber()))
      return;
   if (!OrderSelect(parentTicket, SELECT_BY_TICKET) || OrderCloseTime() != 0)
      return;

   // Skip for now (don't claim) while the market is closed/frozen - retry once trading reopens.
   if (!MarketIsOpenForTrading())
      return;

   RefreshRates();
   double entry = OrderOpenPrice();
   double adverseMove = (parentType == OP_BUY) ? entry - Bid : Ask - entry;
   if (adverseMove < SecondEntryTriggerPips * SpecPipSize)
      return;
   double lots = CalculateLotSize();
   if (lots <= 0 || !SaveSecondEntryClaim(key, parentTicket))
      return;

   double price = (parentType == OP_BUY) ? Ask : Bid;
   double sl = (parentType == OP_BUY) ? price - SecondEntryStopLossPips * SpecPipSize
                                      : price + SecondEntryStopLossPips * SpecPipSize;
   double tp = (parentType == OP_BUY) ? price + SecondEntryTakeProfitPips * SpecPipSize
                                      : price - SecondEntryTakeProfitPips * SpecPipSize;
   ResetLastError();
   int ticket = OrderSend(Symbol(), parentType, lots, price, Slippage, sl, tp,
                          "pb-ema-2nd-entry:" + IntegerToString(parentTicket) + ";",
                          SecondEntryMagicNumber(), 0, parentType == OP_BUY ? clrLime : clrRed);
   if (ticket < 0)
   {
      int error = GetLastError();
      // Retry only definite rejections. A timeout/unknown result may have filled;
      // keep its claim so a later tick/restart cannot submit a duplicate.
      bool rejected = (error >= 129 && error <= 138) || error == 140 ||
                      error == 146 || error == 148 || error == 4109 || error == 4112;
      if (rejected)
      {
         if (IsTesting())
            testedSecondEntryParent = -1;
         else
         {
            GlobalVariableSet(key, 0.0);
            GlobalVariablesFlush();
         }
      }
      Print("PB-EMA EA: 2nd-entry OrderSend failed, error ", error,
            " parent=", parentTicket, " automatic retry=", rejected,
            rejected ? "" : " - claim retained; check broker orders before clearing " + key);
   }
   else
      Print("PB-EMA EA: opened 2nd-entry ticket=", ticket, " parent=", parentTicket,
            " lots=", lots, " price=", price, " sl=", sl, " tp=", tp);
}

// One second entry per first-entry ticket, even after that second entry closes.
// Atomic locking coordinates updated EA copies within ONE MT4 terminal only.
void ManageSecondEntry()
{
   if (SecondEntryTriggerPips <= 0)
      return;
   for (int i = 0; i < OrdersTotal(); i++)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if (OrderMagicNumber() != MagicNumber || OrderSymbol() != Symbol() ||
          (OrderType() != OP_BUY && OrderType() != OP_SELL))
         continue;
      int parentTicket = OrderTicket();
      string key = SecondEntryKey(parentTicket);
      string lockKey = key + ".lock";
      if (!IsTesting())
      {
         // Reuse existing locks: GlobalVariableTemp can return false when the
         // variable already exists. Another chart may also create it between
         // our existence check and creation attempt. Never reset an existing
         // lock to zero: that would let two charts send at once.
         // No timed lock stealing: OrderSend may still be pending. If an EA is
         // forcibly stopped holding the lock, restart the terminal to release it.
         if (StringLen(lockKey) > 63)
         {
            Print("PB-EMA EA: 2nd-entry lock name exceeds 63 characters, parent=",
                  parentTicket, " key=", lockKey);
            return;
         }
         if (!GlobalVariableCheck(lockKey))
         {
            ResetLastError();
            bool created = GlobalVariableTemp(lockKey);
            int createError = GetLastError();
            if (!created && !GlobalVariableCheck(lockKey))
            {
               Print("PB-EMA EA: cannot initialize 2nd-entry lock, error ", createError,
                     " parent=", parentTicket, " key=", lockKey);
               return;
            }
         }
         if (!GlobalVariableSetOnCondition(lockKey, 1.0, 0.0))
            return;
      }
      ManageSecondEntryForParent(parentTicket, key);
      if (!IsTesting())
         GlobalVariableSetOnCondition(lockKey, 0.0, 1.0);
      return;
   }
}

// Moves SL to entry +/- BreakEvenOffsetPips once price has moved far enough in favor,
// mirroring _maybe_apply_break_even_stop() in trading_bot/mt5_execution.py. The 1st
// entry triggers at BreakEvenTriggerPips, the 2nd entry triggers separately at
// SecondEntryTrailTriggerPips - both then share the same UseTrailingStop/
// TrailingStopPips/BreakEvenOffsetPips behavior once triggered.
void ManageOpenPositions()
{
   // OrderModify also gets rejected with "Market is closed" during the same freeze windows.
   if (!MarketIsOpenForTrading())
      return;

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
