#property strict
#property script_show_confirm false
#property description "One-shot account-wide MT4 status report: open charts, inferred PB-EMA state, trade readiness, and live orders."

input int    AnchorEmaLen                 = 200;
input double SpecMinConfirmPipsLong       = 50.0;
input double SpecMinConfirmPipsShort      = 50.0;
input double BiasChangeMinPipsLong        = 40.0;
input double BiasChangeMinPipsShort       = 40.0;
input double SpecPipSize                   = 0.1;
input bool   SpecEntryOnTouch              = true;
input int    SpecRetestExpiryBars          = 0;
input int    HistoryBarsToScan             = 5000;
input int    MagicNumberForReadiness       = -1; // Set to the EA magic number to check its existing-position gate.
input int    StaleQuoteSeconds             = 120;

string OrderTypeName(int orderType)
{
   if(orderType == OP_BUY) return "BUY";
   if(orderType == OP_SELL) return "SELL";
   if(orderType == OP_BUYLIMIT) return "BUY LIMIT";
   if(orderType == OP_SELLLIMIT) return "SELL LIMIT";
   if(orderType == OP_BUYSTOP) return "BUY STOP";
   if(orderType == OP_SELLSTOP) return "SELL STOP";
   return "UNKNOWN";
}

bool HasOpenPosition(string symbol, int magic)
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      if(OrderSymbol() != symbol || OrderMagicNumber() != magic)
         continue;
      if(OrderType() == OP_BUY || OrderType() == OP_SELL)
         return true;
   }
   return false;
}

void ReplayPBEMA(string symbol, int timeframe, int barsAvailable,
                 string &outerState, string &armedState,
                 int &barsSinceArm, double &channelTop, double &channelBottom)
{
   outerState = "IN_CHANNEL";
   armedState = "NONE";
   barsSinceArm = 0;
   channelTop = 0.0;
   channelBottom = 0.0;

   int scanBars = MathMin(barsAvailable - 2, HistoryBarsToScan);
   if(scanBars < 2)
      return;

   double confirmLong = SpecMinConfirmPipsLong * SpecPipSize;
   double confirmShort = SpecMinConfirmPipsShort * SpecPipSize;
   double biasLong = BiasChangeMinPipsLong * SpecPipSize;
   double biasShort = BiasChangeMinPipsShort * SpecPipSize;

   // Replay the closed bars to approximate the EA's private state machine.
   for(int shift = scanBars; shift >= 1; shift--)
   {
      double emaHigh = iMA(symbol, timeframe, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, shift);
      double emaClose = iMA(symbol, timeframe, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, shift);
      channelTop = MathMax(emaHigh, emaClose);
      channelBottom = MathMin(emaHigh, emaClose);
      double barClose = iClose(symbol, timeframe, shift);

      string state = "IN_CHANNEL";
      if(barClose > channelTop + biasLong)
         state = "ABOVE";
      else if(barClose < channelBottom - biasShort)
         state = "BELOW";

      if(state != "IN_CHANNEL" && state != outerState)
      {
         if(outerState == "BELOW" && state == "ABOVE")
         {
            armedState = "PENDING_BULL";
            barsSinceArm = 0;
         }
         else if(outerState == "ABOVE" && state == "BELOW")
         {
            armedState = "PENDING_BEAR";
            barsSinceArm = 0;
         }
         outerState = state;
      }

      if(armedState == "PENDING_BULL")
      {
         if(barsSinceArm >= 1 && iHigh(symbol, timeframe, shift) >= channelTop + confirmLong)
            armedState = "BULL";
         barsSinceArm++;
      }
      else if(armedState == "PENDING_BEAR")
      {
         if(barsSinceArm >= 1 && iLow(symbol, timeframe, shift) <= channelBottom - confirmShort)
            armedState = "BEAR";
         barsSinceArm++;
      }
      else if(armedState != "NONE")
      {
         barsSinceArm++;
      }

      if(SpecRetestExpiryBars > 0 && armedState != "NONE" && barsSinceArm > SpecRetestExpiryBars)
      {
         armedState = "NONE";
         barsSinceArm = 0;
      }
   }
}

void ReportChart(long chartId)
{
   string symbol = ChartSymbol(chartId);
   int timeframe = (int)ChartPeriod(chartId);
   string expertName = ChartGetString(chartId, CHART_EXPERT_NAME);
   int barsAvailable = iBars(symbol, timeframe);
   string outerState, armedState;
   int barsSinceArm;
   double channelTop, channelBottom;

   ReplayPBEMA(symbol, timeframe, barsAvailable, outerState, armedState,
               barsSinceArm, channelTop, channelBottom);

   Print("============================================================");
   Print("CHART ", chartId, " | ", symbol, " ", EnumToString((ENUM_TIMEFRAMES)timeframe),
         " | EA=", (expertName == "" ? "(none / unavailable)" : expertName));

   if(barsAvailable < AnchorEmaLen + 3 || channelTop <= 0.0 || channelBottom <= 0.0)
   {
      Print("PB-EMA estimate unavailable: insufficient chart history or EMA data. Bars=", barsAvailable);
      return;
   }

   double bid = MarketInfo(symbol, MODE_BID);
   double liveEmaHigh = iMA(symbol, timeframe, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, 0);
   double liveEmaClose = iMA(symbol, timeframe, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, 0);
   double liveTop = MathMax(liveEmaHigh, liveEmaClose);
   double liveBottom = MathMin(liveEmaHigh, liveEmaClose);
   double liveBarClose = iClose(symbol, timeframe, 0);
   datetime quoteTime = (datetime)MarketInfo(symbol, MODE_TIME);
   int quoteAge = (quoteTime > 0 ? (int)(TimeCurrent() - quoteTime) : -1);
   bool marketAllowed = (MarketInfo(symbol, MODE_TRADEALLOWED) != 0);
   bool quoteFresh = (quoteAge < 0 || quoteAge <= StaleQuoteSeconds);
   bool terminalAllowsTrade = IsTradeAllowed();

   bool touchReady = false;
   string touchText = "not armed";
   if(armedState == "BULL")
   {
      bool touched = (bid <= liveTop);
      bool candleConfirmed = (liveBarClose >= liveTop);
      touchReady = SpecEntryOnTouch ? touched : (touched && candleConfirmed);
      touchText = StringFormat("BUY retest: Bid %.5f <= live channel top %.5f; entry-on-touch=%s",
                               bid, liveTop, (SpecEntryOnTouch ? "yes" : "no"));
      if(!SpecEntryOnTouch)
         touchText += StringFormat("; current bar close %.5f must remain >= top", liveBarClose);
   }
   else if(armedState == "BEAR")
   {
      bool touched = (bid >= liveBottom);
      bool candleConfirmed = (liveBarClose <= liveBottom);
      touchReady = SpecEntryOnTouch ? touched : (touched && candleConfirmed);
      touchText = StringFormat("SELL retest: Bid %.5f >= live channel bottom %.5f; entry-on-touch=%s",
                               bid, liveBottom, (SpecEntryOnTouch ? "yes" : "no"));
      if(!SpecEntryOnTouch)
         touchText += StringFormat("; current bar close %.5f must remain <= bottom", liveBarClose);
   }

   bool positionGateKnown = (MagicNumberForReadiness >= 0);
   bool positionExists = (positionGateKnown && HasOpenPosition(symbol, MagicNumberForReadiness));
   bool ready = touchReady && marketAllowed && quoteFresh && terminalAllowsTrade &&
                (!positionGateKnown || !positionExists);

   Print("PB-EMA REPLAY (estimate; uses the inspector inputs, not EA private memory): bias=", outerState,
         " armed=", armedState, " barsSinceArm=", barsSinceArm);
   Print("Last closed-bar channel: top=", DoubleToString(channelTop, (int)MarketInfo(symbol, MODE_DIGITS)),
         " bottom=", DoubleToString(channelBottom, (int)MarketInfo(symbol, MODE_DIGITS)));
   Print("Entry trigger: ", touchText, " | touched/confirmed=", (touchReady ? "YES" : "NO"));
   Print("Execution gates: symbolTradeAllowed=", (marketAllowed ? "YES" : "NO"),
         " quoteFresh=", (quoteFresh ? "YES" : "NO"),
         " terminalTradeAllowed=", (terminalAllowsTrade ? "YES" : "NO"),
         " quoteAgeSeconds=", quoteAge);

   if(positionGateKnown)
      Print("One-position gate (magic ", MagicNumberForReadiness, ")=", (positionExists ? "BLOCKED" : "CLEAR"));
   else
      Print("One-position gate=UNKNOWN; set MagicNumberForReadiness to the chart EA's magic number.");

   Print("Trade readiness estimate=", (ready ? "READY (confirm exact EA inputs/state)" : "NOT READY / UNKNOWN"));
   Print("Other private EA gates, including alert cooldown and whether this arm cycle already fired, cannot be read by a separate script.");
}

void ReportLiveOrders()
{
   Print("================ ACCOUNT-WIDE LIVE ORDERS ================");
   int found = 0;
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(!OrderSelect(i, SELECT_BY_POS, MODE_TRADES))
         continue;
      found++;
      Print(OrderSymbol(), " | ", OrderTypeName(OrderType()), " | ticket=", OrderTicket(),
            " | magic=", OrderMagicNumber(), " | lots=", DoubleToString(OrderLots(), 2),
            " | open=", DoubleToString(OrderOpenPrice(), (int)MarketInfo(OrderSymbol(), MODE_DIGITS)),
            " | SL=", DoubleToString(OrderStopLoss(), (int)MarketInfo(OrderSymbol(), MODE_DIGITS)),
            " | TP=", DoubleToString(OrderTakeProfit(), (int)MarketInfo(OrderSymbol(), MODE_DIGITS)),
            " | comment=", OrderComment());
   }
   if(found == 0)
      Print("No open positions or pending orders.");
}

void OnStart()
{
   Print("PB-EMA MT4 STATUS INSPECTOR | account=", AccountNumber(), " | server=", AccountServer());
   Print("Replay inputs: EMA=", AnchorEmaLen,
         " confirm(long/short)=", DoubleToString(SpecMinConfirmPipsLong, 1), "/", DoubleToString(SpecMinConfirmPipsShort, 1),
         " bias-change(long/short)=", DoubleToString(BiasChangeMinPipsLong, 1), "/", DoubleToString(BiasChangeMinPipsShort, 1),
         " pipSize=", DoubleToString(SpecPipSize, 5), " historyBars=", HistoryBarsToScan);
   Print("Match these inputs to each EA instance. Replay is a best-effort estimate, not its live private bias/armed state.");

   int chartCount = 0;
   long chartId = ChartFirst();
   while(chartId >= 0)
   {
      chartCount++;
      ReportChart(chartId);
      chartId = ChartNext(chartId);
   }
   if(chartCount == 0)
      Print("No open charts found.");

   ReportLiveOrders();
   Print("Inspector finished. Run it again for a fresh snapshot; it does not remain running.");
}