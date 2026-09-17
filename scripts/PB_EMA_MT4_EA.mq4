#property strict
#property description "Self-contained PB-EMA '200 Channel Retest (Spec v2)' EA: detects the signal and places/manages the trade directly in MT4 - no Python bot or webhook involved."

input int    AnchorEmaLen         = 200;
input double SpecMinConfirmPips   = 65.0;
input double BiasChangeMinPips    = 50.0; // close must be this far beyond the channel to flip the bias
input double SpecPipSize          = 0.1;
input bool   SpecEntryOnTouch     = true;
input int    SpecRetestExpiryBars = 0;   // 0 = off
input int    AlertCooldownMinutes = 30;  // 0 = off

input int    MagicNumber          = 20260917;
input double LotPer1000Balance    = 0.02;  // lots per 1000 account balance; ignored if FixedLot > 0
input double FixedLot             = 0.0;   // > 0 overrides balance-based sizing
input double StopLossPips         = 80.0;
input double TakeProfitPips       = 80.0;
input double BreakEvenTriggerPips = 50.0;  // favorable move required before SL moves to break-even
input double BreakEvenOffsetPips  = 4.0;   // SL is set this far beyond entry once triggered
input int    Slippage             = 5;

string   specLastOuterState  = "IN_CHANNEL";
string   specArmedRetest     = "NONE";
int      specBarsSinceArm    = 0;
double   specTop             = 0.0;
double   specBot             = 0.0;
double   specMinConfirmDist  = 0.0;
double   biasChangeMinDist   = 0.0;
// Identifies the current arm cycle so a signal can fire at most once per cycle,
// same generation-counter fix applied to the Pine script version of this logic.
int      specArmGeneration   = 0;
int      specFiredGeneration = -1;
bool     specTouchFiredThisBar = false;
datetime lastBarTime          = 0;
datetime lastAlertTime         = 0;

int OnInit()
{
   specMinConfirmDist = SpecMinConfirmPips * SpecPipSize;
   biasChangeMinDist = BiasChangeMinPips * SpecPipSize;
   // Makes it unambiguous from the Journal alone which of the logged-in accounts this is trading.
   Print("PB-EMA EA: attached to account ", AccountNumber(), " (", AccountName(), ") on server ", AccountServer());
   return (INIT_SUCCEEDED);
}

void OnTick()
{
   if (Time[0] != lastBarTime)
   {
      // Bar[1] just closed (bar[0] is the newly forming one) - this is the MT4
      // equivalent of Pine's `if barstate.isconfirmed` block.
      ProcessConfirmedBar();
      lastBarTime = Time[0];
      specTouchFiredThisBar = false;
   }

   bool inCooldown = (AlertCooldownMinutes > 0 && lastAlertTime > 0 &&
                      (TimeCurrent() - lastAlertTime) < AlertCooldownMinutes * 60);
   CheckTouchAndFire(inCooldown);
   ManageBreakEven();
}

void ProcessConfirmedBar()
{
   double anchorHigh  = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, 1);
   double anchorClose = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, 1);
   specTop = MathMax(anchorHigh, anchorClose);
   specBot = MathMin(anchorHigh, anchorClose);

   // Bias only flips once a bar closes BiasChangeMinPips beyond the channel,
   // not merely beyond it - this is separate from specMinConfirmDist below,
   // which gates the later breakout-confirm step once already armed.
   string specState = "IN_CHANNEL";
   if (Close[1] > specTop + biasChangeMinDist)
      specState = "ABOVE";
   else if (Close[1] < specBot - biasChangeMinDist)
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
      if (specBarsSinceArm >= 1 && High[1] >= specTop + specMinConfirmDist)
         specArmedRetest = "BULL";
      specBarsSinceArm++;
   }
   else if (specArmedRetest == "PENDING_BEAR")
   {
      if (specBarsSinceArm >= 1 && Low[1] <= specBot - specMinConfirmDist)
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
}

void CheckTouchAndFire(bool inCooldown)
{
   if (specTouchFiredThisBar || inCooldown || specFiredGeneration == specArmGeneration)
      return;

   if (specArmedRetest == "BULL")
   {
      bool touched = (Low[0] <= specTop);
      bool valid = SpecEntryOnTouch ? touched : (touched && Close[0] >= specTop);
      if (valid)
         FireSignal("buy");
   }
   else if (specArmedRetest == "BEAR")
   {
      bool touched = (High[0] >= specBot);
      bool valid = SpecEntryOnTouch ? touched : (touched && Close[0] <= specBot);
      if (valid)
         FireSignal("sell");
   }
}

void FireSignal(string side)
{
   specTouchFiredThisBar = true;
   specFiredGeneration = specArmGeneration;
   lastAlertTime = TimeCurrent();
   PlaceTrade(side);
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

void PlaceTrade(string side)
{
   // One position per magic+symbol at a time - a fresh touch never stacks onto an existing trade.
   if (PositionOpenForThisEA())
   {
      Print("PB-EMA EA: skip ", side, " signal - a position is already open for magic ", MagicNumber);
      return;
   }

   double lots = CalculateLotSize();
   if (lots <= 0)
   {
      Print("PB-EMA EA: skip ", side, " signal - computed lot size is 0");
      return;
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
      Print("PB-EMA EA: OrderSend failed, error ", GetLastError(), " side=", side, " lots=", lots, " price=", price);
   else
      Print("PB-EMA EA: opened ", side, " ticket=", ticket, " lots=", lots, " price=", price, " sl=", sl, " tp=", tp);
}

// Moves SL to entry +/- BreakEvenOffsetPips once price has moved BreakEvenTriggerPips in favor,
// mirroring _maybe_apply_break_even_stop() in trading_bot/mt5_execution.py.
void ManageBreakEven()
{
   if (BreakEvenTriggerPips <= 0)
      return;

   double triggerDist = BreakEvenTriggerPips * SpecPipSize;
   double offsetDist  = BreakEvenOffsetPips * SpecPipSize;

   for (int i = 0; i < OrdersTotal(); i++)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if (OrderMagicNumber() != MagicNumber || OrderSymbol() != Symbol())
         continue;
      if (OrderType() != OP_BUY && OrderType() != OP_SELL)
         continue;

      double entry = OrderOpenPrice();
      double currentSl = OrderStopLoss();
      double markPrice = (OrderType() == OP_BUY) ? Bid : Ask;
      double favorableMove = (OrderType() == OP_BUY) ? (markPrice - entry) : (entry - markPrice);
      if (favorableMove < triggerDist)
         continue;

      double desiredSl = (OrderType() == OP_BUY) ? (entry + offsetDist) : (entry - offsetDist);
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
