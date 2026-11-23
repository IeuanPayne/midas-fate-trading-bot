#property strict
#property description "XAUUSD 3-bar reversal stop-order EA (see header comment below for full rules)."

// BUY: bull candle (A), then a single bear candle (B) closing below A's open, then a bull
// candle (C, the "set up candle") closing above A's open. Places a BuyStop at C's high, SL
// at C's low, TP = TakeProfitMultiple x C's range. SELL is the mirror. The pending order
// must fill within the very next candle after C or it is cancelled. Once filled: a candle
// closing in floating loss moves TP to break-even; reaching 1R floating profit moves SL to
// break-even and lets the trade run to the original target.

input ENUM_TIMEFRAMES Timeframe          = PERIOD_M5;  // signal timeframe the 3-bar pattern is evaluated on (independent of chart period)
input double           TakeProfitMultiple = 3.0;        // TP distance = this x the set-up candle's High-Low range
input double           StopBufferPips     = 2.0;        // extra distance added beyond the candle's low/high for SL, to absorb spread/slippage
input double           PipSize            = 0.1;        // price units per "pip" for this symbol/broker (XAUUSD is often 0.1 or 0.01 - check Market Watch)
input bool             RequireStrongerClose = false;    // true = also require C's close to beat A's close (not just A's open) - spec's "even better" bonus as a hard filter
input double           MaxSpreadPips      = 0.0;        // 0 = disabled; skip placing NEW setups while spread exceeds this
input double           BreakEvenOffsetPips = 0.0;       // extra favorable offset added beyond entry when moving SL/TP to break-even (0 = exact entry price)
input bool             EnableNegativeCloseToBreakEven = true; // a candle closing in floating loss moves TP to break-even
input bool             EnableOneRToBreakEven          = true; // 1R floating profit moves SL to break-even

input int    MagicNumber        = 20261023;
input double LotPer1000Balance  = 0.01;   // lots per 1000 account balance; ignored if FixedLot > 0
input double FixedLot           = 0.0;    // > 0 overrides balance-based sizing
input int    Slippage           = 5;
input int    StaleQuoteSeconds  = 120;    // no fresh tick within this many seconds = treat the market as closed/frozen and hold off on new pending orders
input bool   DebugLog           = true;

// --- single trade "slot": this EA only ever manages one setup/trade at a time ---
int      slotTicket      = -1;
int      slotDirection   = 0;        // 1 = buy, -1 = sell, 0 = empty
datetime slotPlacedTime  = 0;        // open time (on Timeframe) of the candle the pending order was placed in - it must fill within that same candle
double   slotEntryPrice  = 0.0;
double   slotRange       = 0.0;      // set-up candle's High-Low range: the "R" used for both the 1R trigger and the original TP distance
bool     slotIsLive      = false;    // false = still a pending stop order, true = filled/open position
bool     slotSlMovedToBE = false;
bool     slotTpMovedToBE = false;

datetime lastBarTime = 0;

int OnInit()
{
   Print("XAUUSD 3-Bar Stop-Order EA: attached to account ", AccountNumber(), " (", AccountName(), ") on server ", AccountServer());
   return (INIT_SUCCEEDED);
}

void OnTick()
{
   RefreshSlot();

   datetime currentBarTime = iTime(Symbol(), Timeframe, 0);
   if (currentBarTime != lastBarTime)
   {
      lastBarTime = currentBarTime;
      OnNewBar();
   }

   ManageOpenTradeRealtime(); // 1R-profit -> SL-to-BE is checked every tick, not just on candle close
}

void OnNewBar()
{
   // The candle the pending order needed to fill within has now closed - void it if still unfilled.
   if (slotTicket != -1 && !slotIsLive && iTime(Symbol(), Timeframe, 0) != slotPlacedTime)
      ExpireSlotOrder();

   if (slotTicket != -1 && slotIsLive)
      CheckNegativeCloseRule();

   if (slotTicket == -1)
   {
      if (!TryBuySetup())
         TrySellSetup();
   }
}

// --- pattern detection ---------------------------------------------------

bool TryBuySetup()
{
   double openA  = iOpen(Symbol(), Timeframe, 3);
   double closeA = iClose(Symbol(), Timeframe, 3);
   double openB  = iOpen(Symbol(), Timeframe, 2);
   double closeB = iClose(Symbol(), Timeframe, 2);
   double openC  = iOpen(Symbol(), Timeframe, 1);
   double closeC = iClose(Symbol(), Timeframe, 1);
   double highC  = iHigh(Symbol(), Timeframe, 1);
   double lowC   = iLow(Symbol(), Timeframe, 1);

   bool bullA = closeA > openA;
   bool bearB = closeB < openB && closeB < openA;
   bool bullC = closeC > openC && closeC > openA;
   if (RequireStrongerClose)
      bullC = bullC && closeC > closeA;

   if (!(bullA && bearB && bullC))
      return false;

   PlaceSetupOrder(1, highC, lowC);
   return true;
}

bool TrySellSetup()
{
   double openA  = iOpen(Symbol(), Timeframe, 3);
   double closeA = iClose(Symbol(), Timeframe, 3);
   double openB  = iOpen(Symbol(), Timeframe, 2);
   double closeB = iClose(Symbol(), Timeframe, 2);
   double openC  = iOpen(Symbol(), Timeframe, 1);
   double closeC = iClose(Symbol(), Timeframe, 1);
   double highC  = iHigh(Symbol(), Timeframe, 1);
   double lowC   = iLow(Symbol(), Timeframe, 1);

   bool bearA = closeA < openA;
   bool bullB = closeB > openB && closeB > openA;
   bool bearC = closeC < openC && closeC < openA;
   if (RequireStrongerClose)
      bearC = bearC && closeC < closeA;

   if (!(bearA && bullB && bearC))
      return false;

   PlaceSetupOrder(-1, highC, lowC);
   return true;
}

// direction: 1 = buy (entry at candleHigh), -1 = sell (entry at candleLow)
void PlaceSetupOrder(int direction, double candleHigh, double candleLow)
{
   if (!MarketIsOpenForTrading())
      return;
   if (MaxSpreadPips > 0 && (Ask - Bid) > MaxSpreadPips * PipSize)
      return;

   double lots = CalculateLotSize();
   if (lots <= 0)
   {
      Print("3-Bar Stop-Order EA: skip setup - computed lot size is 0");
      return;
   }

   double range = candleHigh - candleLow;
   if (range <= 0)
      return;

   int    orderType;
   double entry, sl, tp;
   if (direction == 1)
   {
      orderType = OP_BUYSTOP;
      entry = NormalizeDouble(candleHigh, Digits);
      sl    = NormalizeDouble(candleLow - StopBufferPips * PipSize, Digits);
      tp    = NormalizeDouble(entry + TakeProfitMultiple * range, Digits);
   }
   else
   {
      orderType = OP_SELLSTOP;
      entry = NormalizeDouble(candleLow, Digits);
      sl    = NormalizeDouble(candleHigh + StopBufferPips * PipSize, Digits);
      tp    = NormalizeDouble(entry - TakeProfitMultiple * range, Digits);
   }

   ResetLastError();
   int ticket = OrderSend(Symbol(), orderType, lots, entry, Slippage, sl, tp, "3BarStop", MagicNumber, 0, clrDodgerBlue);
   if (ticket < 0)
   {
      Print("3-Bar Stop-Order EA: OrderSend failed, error ", GetLastError(), " direction=", direction);
      return;
   }

   slotTicket      = ticket;
   slotDirection   = direction;
   slotPlacedTime  = iTime(Symbol(), Timeframe, 0);
   slotRange       = range;
   slotIsLive      = false;
   slotSlMovedToBE = false;
   slotTpMovedToBE = false;

   if (DebugLog)
      Print("3-Bar Stop-Order EA: placed ", (direction == 1 ? "BuyStop" : "SellStop"), " ticket=", ticket,
            " entry=", entry, " sl=", sl, " tp=", tp, " range=", range);
}

// --- trade management ------------------------------------------------------

void ExpireSlotOrder()
{
   ResetLastError();
   bool ok = OrderDelete(slotTicket);
   if (!ok)
      Print("3-Bar Stop-Order EA: expire OrderDelete failed, error ", GetLastError(), " ticket=", slotTicket);
   else if (DebugLog)
      Print("3-Bar Stop-Order EA: setup voided (unfilled within its candle), ticket=", slotTicket);
   ResetSlot();
}

// Candle-close triggered: a bar closing in floating loss de-risks the trade to a break-even exit.
void CheckNegativeCloseRule()
{
   if (!EnableNegativeCloseToBreakEven)
      return;
   if (slotSlMovedToBE || slotTpMovedToBE)
      return;

   double lastClose = iClose(Symbol(), Timeframe, 1);
   bool negative = (slotDirection == 1) ? (lastClose < slotEntryPrice) : (lastClose > slotEntryPrice);
   if (!negative)
      return;

   double beOffset = BreakEvenOffsetPips * PipSize;
   double newTp = (slotDirection == 1) ? slotEntryPrice + beOffset : slotEntryPrice - beOffset;
   newTp = NormalizeDouble(newTp, Digits);

   ResetLastError();
   bool ok = OrderModify(slotTicket, OrderOpenPrice(), OrderStopLoss(), newTp, 0, clrOrange);
   if (ok)
   {
      slotTpMovedToBE = true;
      if (DebugLog)
         Print("3-Bar Stop-Order EA: candle closed in loss - TP moved to break-even, ticket=", slotTicket);
   }
   else
      Print("3-Bar Stop-Order EA: break-even TP OrderModify failed, error ", GetLastError(), " ticket=", slotTicket);
}

// Checked every tick (not just on candle close): 1R favorable move moves SL to break-even, target untouched.
void ManageOpenTradeRealtime()
{
   if (!EnableOneRToBreakEven)
      return;
   if (slotTicket == -1 || !slotIsLive)
      return;
   if (slotSlMovedToBE || slotTpMovedToBE)
      return;

   double favorable = (slotDirection == 1) ? (Bid - slotEntryPrice) : (slotEntryPrice - Ask);
   if (favorable < slotRange)
      return;

   double beOffset = BreakEvenOffsetPips * PipSize;
   double newSl = (slotDirection == 1) ? slotEntryPrice + beOffset : slotEntryPrice - beOffset;
   newSl = NormalizeDouble(newSl, Digits);

   ResetLastError();
   bool ok = OrderModify(slotTicket, OrderOpenPrice(), newSl, OrderTakeProfit(), 0, clrLime);
   if (ok)
   {
      slotSlMovedToBE = true;
      if (DebugLog)
         Print("3-Bar Stop-Order EA: 1R profit reached - SL moved to break-even, ticket=", slotTicket);
   }
   else
      Print("3-Bar Stop-Order EA: break-even SL OrderModify failed, error ", GetLastError(), " ticket=", slotTicket);
}

// Re-reads the slot's ticket every tick: detects stop-order fills, SL/TP hits, and manual/other closes.
void RefreshSlot()
{
   if (slotTicket == -1)
      return;

   if (!OrderSelect(slotTicket, SELECT_BY_TICKET))
   {
      ResetSlot();
      return;
   }
   if (OrderCloseTime() != 0)
   {
      // order was deleted (void) or the position closed (SL/TP hit)
      ResetSlot();
      return;
   }

   int type = OrderType();
   if (type == OP_BUYSTOP || type == OP_SELLSTOP)
   {
      slotIsLive = false;
   }
   else if (type == OP_BUY || type == OP_SELL)
   {
      if (!slotIsLive)
      {
         slotIsLive = true;
         slotEntryPrice = OrderOpenPrice();
         if (DebugLog)
            Print("3-Bar Stop-Order EA: setup filled, ticket=", slotTicket, " entry=", slotEntryPrice);
      }
   }
}

void ResetSlot()
{
   slotTicket      = -1;
   slotDirection   = 0;
   slotPlacedTime  = 0;
   slotEntryPrice  = 0.0;
   slotRange       = 0.0;
   slotIsLive      = false;
   slotSlMovedToBE = false;
   slotTpMovedToBE = false;
}

// MODE_TRADEALLOWED alone is unreliable on some brokers (stays true through a closed
// session) - combined with a quote-staleness check (no fresh tick = feed is frozen).
bool MarketIsOpenForTrading()
{
   if (MarketInfo(Symbol(), MODE_TRADEALLOWED) == 0)
      return false;
   datetime lastQuoteTime = (datetime)MarketInfo(Symbol(), MODE_TIME);
   if (lastQuoteTime <= 0)
      return true;
   return (TimeCurrent() - lastQuoteTime) <= StaleQuoteSeconds;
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
