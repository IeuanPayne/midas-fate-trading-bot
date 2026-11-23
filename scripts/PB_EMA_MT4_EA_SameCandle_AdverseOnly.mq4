#property strict
#property description "PB-EMA same-candle-confirm EA: wait for an EMA-channel retest, then place one trade after an adverse move from the touch."

input int    AnchorEmaLen              = 200;
input double SpecMinConfirmPipsLong    = 120.0;
input double SpecMinConfirmPipsShort   = 120.0;
input double BiasChangeMinPipsLong     = 100.0;
input double BiasChangeMinPipsShort    = 100.0;
input double SpecPipSize               = 0.1;
input bool   SpecEntryOnTouch          = true;
input int    SpecRetestExpiryBars      = 0;
input int    AlertCooldownMinutes      = 15;

input int    MagicNumber               = 20261028;
input double LotPer1000Balance         = 0.01;
input double FixedLot                  = 0.0;
input double AdverseEntryDistancePips  = 50.0;
input double StopLossPips              = 100.0;
input double TakeProfitPips            = 100.0;
input double BreakEvenTriggerPips      = 70.0;
input double BreakEvenOffsetPips       = 4.0;
input bool   UseTrailingStop           = false;
input double TrailingStopPips          = 15.0;

input int    Slippage                  = 5;
input bool   DebugLog                  = true;
input int    HistoryBarsToScan         = 5000;
input bool   AvoidWeekendGap           = false;
input int    WeekendFlattenDay         = 5;
input int    WeekendFlattenHour        = 20;
input int    StaleQuoteSeconds          = 120;
input int    RetryIntervalSeconds       = 5;

string   specLastOuterState = "IN_CHANNEL";
string   specArmedRetest = "NONE";
int      specBarsSinceArm = 0;
double   specTop = 0.0;
double   specBot = 0.0;
double   specMinConfirmDistLong = 0.0;
double   specMinConfirmDistShort = 0.0;
double   biasChangeMinDistLong = 0.0;
double   biasChangeMinDistShort = 0.0;
int      specArmGeneration = 0;
int      specFiredGeneration = -1;
bool     specTouchFiredThisBar = false;
datetime lastBarTime = 0;
datetime lastAlertTime = 0;
datetime lastRetryableFailureTime = 0;

int      pendingEntryState = 0; // 0=none, 1=waiting for adverse move, 2=send outcome needs checking
int      pendingEntrySide = 0;  // 1=buy, -1=sell
double   pendingEntryReference = 0.0;

int OnInit()
{
   if (SpecPipSize <= 0 || AdverseEntryDistancePips < 0 || StopLossPips <= 0 || TakeProfitPips <= 0)
      return INIT_PARAMETERS_INCORRECT;

   specMinConfirmDistLong = SpecMinConfirmPipsLong * SpecPipSize;
   specMinConfirmDistShort = SpecMinConfirmPipsShort * SpecPipSize;
   biasChangeMinDistLong = BiasChangeMinPipsLong * SpecPipSize;
   biasChangeMinDistShort = BiasChangeMinPipsShort * SpecPipSize;
   LoadPendingEntry();

   Print("PB-EMA adverse-only EA: attached to account ", AccountNumber(), " (", AccountName(),
         ") on server ", AccountServer(), " symbol ", Symbol(), " timeframe ", Period());

   int barsToScan = MathMin(Bars - 2, HistoryBarsToScan);
   for (int bar = barsToScan; bar >= 1; bar--)
   {
      if (bar + 1 < Bars)
      {
         ProcessConfirmedBar(bar + 1);
         specTouchFiredThisBar = false;
      }
      CheckTouchAndArm(bar, false);
   }
   lastBarTime = Time[0];
   Print("PB-EMA adverse-only EA: backfilled ", barsToScan, " bars - bias=", specLastOuterState,
         " armed=", specArmedRetest, " pendingState=", pendingEntryState);
   return INIT_SUCCEEDED;
}

void OnTick()
{
   if (Time[0] != lastBarTime)
   {
      ProcessConfirmedBar(1);
      lastBarTime = Time[0];
      specTouchFiredThisBar = false;
   }

   if (InWeekendGapWindow())
      FlattenPositions();
   else
   {
      CheckTouchAndArm(0, true);
      ManagePendingEntry();
   }
   ManageOpenPosition();
}

void ProcessConfirmedBar(int shift)
{
   double anchorHigh = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, shift);
   double anchorClose = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, shift);
   specTop = MathMax(anchorHigh, anchorClose);
   specBot = MathMin(anchorHigh, anchorClose);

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
      if (High[shift] >= specTop + specMinConfirmDistLong)
         specArmedRetest = "BULL";
      specBarsSinceArm++;
   }
   else if (specArmedRetest == "PENDING_BEAR")
   {
      if (Low[shift] <= specBot - specMinConfirmDistShort)
         specArmedRetest = "BEAR";
      specBarsSinceArm++;
   }
   else if (specArmedRetest != "NONE")
      specBarsSinceArm++;

   if (SpecRetestExpiryBars > 0 && specArmedRetest != "NONE" && specBarsSinceArm > SpecRetestExpiryBars)
   {
      specArmedRetest = "NONE";
      specBarsSinceArm = 0;
   }

   if (specTouchFiredThisBar)
   {
      specArmedRetest = "NONE";
      specBarsSinceArm = 0;
   }

   if (DebugLog)
      Print("PB-EMA adverse-only debug: shift=", shift, " bias=", specLastOuterState,
            " armed=", specArmedRetest, " barsSinceArm=", specBarsSinceArm,
            " pendingState=", pendingEntryState, " reference=", pendingEntryReference);
}

void CheckTouchAndArm(int shift, bool allowTrade)
{
   bool inCooldown = allowTrade && AlertCooldownMinutes > 0 && lastAlertTime > 0 &&
                     (TimeCurrent() - lastAlertTime) < AlertCooldownMinutes * 60;
   if (specTouchFiredThisBar || inCooldown || specFiredGeneration == specArmGeneration)
      return;
   if (allowTrade && (pendingEntryState != 0 || PositionOpenForThisEA() || !MarketIsOpenForTrading()))
      return;
   if (allowTrade && lastRetryableFailureTime > 0 &&
       (TimeCurrent() - lastRetryableFailureTime) < RetryIntervalSeconds)
      return;

   double touchAnchorHigh = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, shift);
   double touchAnchorClose = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, shift);
   double touchTop = MathMax(touchAnchorHigh, touchAnchorClose);
   double touchBot = MathMin(touchAnchorHigh, touchAnchorClose);

   if (specArmedRetest == "BULL")
   {
      bool touched = allowTrade ? (Bid <= touchTop) : (Low[shift] <= touchTop);
      bool valid = SpecEntryOnTouch ? touched : (touched && Close[shift] >= touchTop);
      if (valid)
         RecordChannelTouch(1, allowTrade);
   }
   else if (specArmedRetest == "BEAR")
   {
      bool touched = allowTrade ? (Bid >= touchBot) : (High[shift] >= touchBot);
      bool valid = SpecEntryOnTouch ? touched : (touched && Close[shift] <= touchBot);
      if (valid)
         RecordChannelTouch(-1, allowTrade);
   }
}

void RecordChannelTouch(int side, bool allowTrade)
{
   if (allowTrade)
   {
      pendingEntrySide = side;
      pendingEntryReference = (side > 0) ? Ask : Bid;
      pendingEntryState = 1;
      if (!SavePendingEntry())
      {
         pendingEntryState = 0;
         pendingEntrySide = 0;
         pendingEntryReference = 0.0;
         return;
      }
      lastAlertTime = TimeCurrent();
      Print("PB-EMA adverse-only EA: channel touched; waiting for ", AdverseEntryDistancePips,
            " adverse pips, side=", side > 0 ? "buy" : "sell", " reference=", pendingEntryReference);
   }
   specTouchFiredThisBar = true;
   specFiredGeneration = specArmGeneration;
}

void ManagePendingEntry()
{
   if (pendingEntryState == 0)
      return;
   if (PositionOpenForThisEA())
   {
      ClearPendingEntry();
      return;
   }
   if (pendingEntryState != 1 || !MarketIsOpenForTrading())
      return;
   if (lastRetryableFailureTime > 0 &&
       (TimeCurrent() - lastRetryableFailureTime) < RetryIntervalSeconds)
      return;

   RefreshRates();
   double adverseMove = (pendingEntrySide > 0)
                        ? pendingEntryReference - Bid
                        : Ask - pendingEntryReference;
   if (adverseMove < AdverseEntryDistancePips * SpecPipSize)
      return;
   SubmitDelayedEntry();
}

void SubmitDelayedEntry()
{
   double lots = CalculateLotSize();
   if (lots <= 0)
   {
      Print("PB-EMA adverse-only EA: cannot place delayed entry; lot size is 0");
      ClearPendingEntry();
      return;
   }

   RefreshRates();
   int orderType = (pendingEntrySide > 0) ? OP_BUY : OP_SELL;
   double price = (pendingEntrySide > 0) ? Ask : Bid;
   double sl = (pendingEntrySide > 0) ? price - StopLossPips * SpecPipSize
                                      : price + StopLossPips * SpecPipSize;
   double tp = (pendingEntrySide > 0) ? price + TakeProfitPips * SpecPipSize
                                      : price - TakeProfitPips * SpecPipSize;

   pendingEntryState = 2;
   if (!SavePendingEntry())
   {
      pendingEntryState = 1;
      return;
   }

   ResetLastError();
   int ticket = OrderSend(Symbol(), orderType, lots, price, Slippage, sl, tp,
                          "pb-ema-adverse-only", MagicNumber, 0,
                          pendingEntrySide > 0 ? clrLime : clrRed);
   if (ticket >= 0)
   {
      Print("PB-EMA adverse-only EA: opened ", pendingEntrySide > 0 ? "buy" : "sell",
            " ticket=", ticket, " lots=", lots, " price=", price, " sl=", sl, " tp=", tp);
      ClearPendingEntry();
      return;
   }

   int error = GetLastError();
   bool retryable = (error == 132 || error == 133 || error == 136 || error == 137 ||
                     error == 138 || error == 146);
   if (retryable)
   {
      pendingEntryState = 1;
      SavePendingEntry();
      lastRetryableFailureTime = TimeCurrent();
   }
   else if (error == 128)
   {
      Print("PB-EMA adverse-only EA: OrderSend timed out; pending state retained to avoid a duplicate. Check orders before resetting ",
            PendingStateKey());
   }
   else
   {
      Print("PB-EMA adverse-only EA: OrderSend failed, error ", error, "; abandoning this touch");
      ClearPendingEntry();
   }
}

bool PositionOpenForThisEA()
{
   for (int i = 0; i < OrdersTotal(); i++)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if (OrderSymbol() == Symbol() && OrderMagicNumber() == MagicNumber &&
          (OrderType() == OP_BUY || OrderType() == OP_SELL))
         return true;
   }
   return false;
}

double CalculateLotSize()
{
   double lots = (FixedLot > 0) ? FixedLot : (AccountBalance() / 1000.0) * LotPer1000Balance;
   double minLot = MarketInfo(Symbol(), MODE_MINLOT);
   double maxLot = MarketInfo(Symbol(), MODE_MAXLOT);
   double lotStep = MarketInfo(Symbol(), MODE_LOTSTEP);
   if (lotStep > 0)
      lots = MathFloor(lots / lotStep) * lotStep;
   lots = MathMax(minLot, MathMin(maxLot, lots));
   return lots;
}

void ManageOpenPosition()
{
   if (!MarketIsOpenForTrading())
      return;
   double offsetDist = BreakEvenOffsetPips * SpecPipSize;
   double trailDist = TrailingStopPips * SpecPipSize;

   for (int i = 0; i < OrdersTotal(); i++)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if (OrderSymbol() != Symbol() || OrderMagicNumber() != MagicNumber ||
          (OrderType() != OP_BUY && OrderType() != OP_SELL))
         continue;

      int orderType = OrderType();
      double entry = OrderOpenPrice();
      double markPrice = (orderType == OP_BUY) ? Bid : Ask;
      double favorableMove = (orderType == OP_BUY) ? markPrice - entry : entry - markPrice;
      if (BreakEvenTriggerPips <= 0 || favorableMove < BreakEvenTriggerPips * SpecPipSize)
         continue;

      double currentSl = OrderStopLoss();
      double desiredSl;
      if (UseTrailingStop)
      {
         double trailSl = (orderType == OP_BUY) ? markPrice - trailDist : markPrice + trailDist;
         desiredSl = (orderType == OP_BUY) ? MathMax(entry + offsetDist, trailSl)
                                           : MathMin(entry - offsetDist, trailSl);
      }
      else
         desiredSl = (orderType == OP_BUY) ? entry + offsetDist : entry - offsetDist;

      bool moreProtective = (orderType == OP_BUY)
                            ? (currentSl <= 0 || desiredSl > currentSl)
                            : (currentSl <= 0 || desiredSl < currentSl);
      if (!moreProtective)
         continue;

      ResetLastError();
      if (!OrderModify(OrderTicket(), entry, desiredSl, OrderTakeProfit(), 0, clrBlue))
         Print("PB-EMA adverse-only EA: OrderModify failed, error ", GetLastError(), " ticket=", OrderTicket());
   }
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

bool InWeekendGapWindow()
{
   if (!AvoidWeekendGap)
      return false;
   int day = DayOfWeek();
   if (day == WeekendFlattenDay && Hour() >= WeekendFlattenHour)
      return true;
   return day > WeekendFlattenDay;
}

void FlattenPositions()
{
   for (int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if (OrderSymbol() != Symbol() || OrderMagicNumber() != MagicNumber ||
          (OrderType() != OP_BUY && OrderType() != OP_SELL))
         continue;
      double closePrice = (OrderType() == OP_BUY) ? Bid : Ask;
      ResetLastError();
      if (!OrderClose(OrderTicket(), OrderLots(), closePrice, Slippage, clrGray))
         Print("PB-EMA adverse-only EA: weekend flatten failed, error ", GetLastError(), " ticket=", OrderTicket());
   }
}

string PendingStateKey()
{
   return "PBAd." + IntegerToString(AccountNumber()) + "." + Symbol() + "." +
          IntegerToString(Period()) + "." + IntegerToString(MagicNumber) + ".state";
}

string PendingSideKey()
{
   return StringSubstr(PendingStateKey(), 0, StringLen(PendingStateKey()) - 6) + ".side";
}

string PendingReferenceKey()
{
   return StringSubstr(PendingStateKey(), 0, StringLen(PendingStateKey()) - 6) + ".ref";
}

bool SavePendingEntry()
{
   string stateKey = PendingStateKey();
   string baseKey = StringSubstr(stateKey, 0, StringLen(stateKey) - 6);
   if (pendingEntryState == 0)
   {
      if (GlobalVariableSet(stateKey, 0.0) == 0)
         return false;
      GlobalVariableSet(baseKey + ".side", 0.0);
      GlobalVariableSet(baseKey + ".ref", 0.0);
   }
   else
   {
      if (GlobalVariableSet(baseKey + ".side", pendingEntrySide) == 0 ||
          GlobalVariableSet(baseKey + ".ref", pendingEntryReference) == 0 ||
          GlobalVariableSet(stateKey, pendingEntryState) == 0)
         return false;
   }
   GlobalVariablesFlush();
   return true;
}

void LoadPendingEntry()
{
   string stateKey = PendingStateKey();
   if (!GlobalVariableCheck(stateKey))
      return;
   pendingEntryState = (int)GlobalVariableGet(stateKey);
   if (pendingEntryState == 1 || pendingEntryState == 2)
   {
      pendingEntrySide = (int)GlobalVariableGet(PendingSideKey());
      pendingEntryReference = GlobalVariableGet(PendingReferenceKey());
      if ((pendingEntrySide != 1 && pendingEntrySide != -1) || pendingEntryReference <= 0)
      {
         pendingEntryState = 0;
         pendingEntrySide = 0;
         pendingEntryReference = 0.0;
         SavePendingEntry();
      }
      else if (pendingEntryState == 2)
         Print("PB-EMA adverse-only EA: found unresolved OrderSend state; checking open orders before retrying");
      else
         Print("PB-EMA adverse-only EA: restored pending ", pendingEntrySide > 0 ? "buy" : "sell",
               " reference=", pendingEntryReference);
   }
   else
   {
      pendingEntryState = 0;
      pendingEntrySide = 0;
      pendingEntryReference = 0.0;
   }
}

void ClearPendingEntry()
{
   pendingEntryState = 0;
   pendingEntrySide = 0;
   pendingEntryReference = 0.0;
   if (!SavePendingEntry())
      Print("PB-EMA adverse-only EA: could not clear pending state; check terminal global ", PendingStateKey());
}