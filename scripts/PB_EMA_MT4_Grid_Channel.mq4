#property strict
#property indicator_chart_window
#property indicator_buffers 6
#property description "EMA channel and threshold guides matching PB_EMA_MT4_EA_Grid. Match inputs and chart timeframe to the EA. Guides are not trade signals."

input int    AnchorEmaLen             = 200;
input double SpecMinConfirmPipsLong   = 50.0;
input double SpecMinConfirmPipsShort  = 50.0;
input double BiasChangeMinPipsLong    = 40.0;
input double BiasChangeMinPipsShort   = 40.0;
input double SpecPipSize              = 0.1;

// Match the running Grid EA. Timeframe is not stored in its orders.
input int    MagicNumber              = 20260960;
input double SecondEntryTriggerPips   = 50.0;
input bool   ShowTradeEntries         = true;
input bool   ShowClosedTradeEntries   = true;
input bool   ShowSecondEntryTrigger   = true;
input color  FirstEntryColor          = clrLimeGreen;
input color  SecondEntryColor         = clrMagenta;
input color  TriggerColor             = clrSilver;

input bool   ShowBiasLevels           = true;
input bool   ShowConfirmationLevels   = false;
input color  ChannelHighColor        = clrDodgerBlue;
input color  ChannelCloseColor       = clrOrange;
input color  BullGuideColor           = clrLimeGreen;
input color  BearGuideColor           = clrTomato;

double anchorHighBuf[], anchorCloseBuf[];
double bullBiasBuf[], bearBiasBuf[];
double bullConfirmBuf[], bearConfirmBuf[];

string tradeObjectPrefix = "";
string activeTradeObjects[];

// Objects preserve exact execution time/price and multiple fills in one candle.
void KeepTradeObject(string name)
{
   int count = ArraySize(activeTradeObjects);
   ArrayResize(activeTradeObjects, count + 1);
   activeTradeObjects[count] = name;
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
}

void PlotSelectedEntry()
{
   bool second = OrderMagicNumber() == MagicNumber + 1;
   string name = tradeObjectPrefix + "entry." + IntegerToString(OrderTicket());
   if (ObjectFind(0, name) < 0)
   {
      ENUM_OBJECT arrow = OrderType() == OP_BUY ? OBJ_ARROW_BUY : OBJ_ARROW_SELL;
      if (!ObjectCreate(0, name, arrow, 0, OrderOpenTime(), OrderOpenPrice()))
         return;
   }
   ObjectMove(0, name, 0, OrderOpenTime(), OrderOpenPrice());
   ObjectSetInteger(0, name, OBJPROP_COLOR, second ? SecondEntryColor : FirstEntryColor);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, 2);
   string detail = (second ? "Second" : "First") + " entry #" + IntegerToString(OrderTicket()) +
                   (OrderType() == OP_BUY ? " BUY @ " : " SELL @ ") +
                   DoubleToString(OrderOpenPrice(), Digits) + " " +
                   TimeToString(OrderOpenTime(), TIME_DATE | TIME_SECONDS);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, detail);
   KeepTradeObject(name);
}

void PlotSelectedTrigger()
{
   // Reference threshold, not a promise of eligibility or execution price.
   // Buy uses Bid; sell uses Ask, exactly as ManageSecondEntryForParent does.
   double distance = SecondEntryTriggerPips * SpecPipSize;
   double price = OrderType() == OP_BUY ? OrderOpenPrice() - distance : OrderOpenPrice() + distance;
   string name = tradeObjectPrefix + "trigger." + IntegerToString(OrderTicket());
   if (ObjectFind(0, name) < 0 && !ObjectCreate(0, name, OBJ_HLINE, 0, 0, price))
      return;
   ObjectSetDouble(0, name, OBJPROP_PRICE1, price);
   ObjectSetInteger(0, name, OBJPROP_COLOR, TriggerColor);
   ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_DASHDOT);
   ObjectSetString(0, name, OBJPROP_TOOLTIP,
                   "Second-entry reference for #" + IntegerToString(OrderTicket()) +
                   (OrderType() == OP_BUY ? ": Bid <= " : ": Ask >= ") +
                   DoubleToString(price, Digits) + " (EA guards still apply)");
   KeepTradeObject(name);
}

void RefreshTradeObjects()
{
   if (tradeObjectPrefix == "")
      return;
   ArrayResize(activeTradeObjects, 0);
   for (int pool = 0; pool < 2; pool++)
   {
      if (pool == 1 && (!ShowTradeEntries || !ShowClosedTradeEntries))
         continue;
      int count = pool == 0 ? OrdersTotal() : OrdersHistoryTotal();
      for (int i = 0; i < count; i++)
      {
         if (!OrderSelect(i, SELECT_BY_POS, pool == 0 ? MODE_TRADES : MODE_HISTORY))
            continue;
         if (OrderSymbol() != Symbol() || (OrderType() != OP_BUY && OrderType() != OP_SELL))
            continue;
         if (OrderMagicNumber() != MagicNumber && OrderMagicNumber() != MagicNumber + 1)
            continue;
         if (ShowTradeEntries)
            PlotSelectedEntry();
         if (pool == 0 && OrderMagicNumber() == MagicNumber &&
             ShowSecondEntryTrigger && SecondEntryTriggerPips > 0)
            PlotSelectedTrigger();
      }
   }
   // Remove stale markers/levels when history filters, account or orders change.
   for (int i = ObjectsTotal(0, -1, -1) - 1; i >= 0; i--)
   {
      string name = ObjectName(0, i, -1, -1);
      if (StringFind(name, tradeObjectPrefix) != 0 || name == tradeObjectPrefix + "owner")
         continue;
      bool keep = false;
      for (int j = 0; j < ArraySize(activeTradeObjects); j++)
         if (activeTradeObjects[j] == name) { keep = true; break; }
      if (!keep)
         ObjectDelete(0, name);
   }
   ChartRedraw(0);
}

void OnTimer()
{
   RefreshTradeObjects();
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   if (tradeObjectPrefix != "")
      ObjectsDeleteAll(0, tradeObjectPrefix);
}

int OnInit()
{
   if (AnchorEmaLen < 1 || SpecPipSize <= 0 ||
       SpecMinConfirmPipsLong < 0 || SpecMinConfirmPipsShort < 0 ||
       BiasChangeMinPipsLong < 0 || BiasChangeMinPipsShort < 0)
   {
      Print("PB-EMA Grid Channel: EMA length and pip size must be positive; distances must be non-negative.");
      return INIT_PARAMETERS_INCORRECT;
   }

   SetIndexBuffer(0, anchorHighBuf);
   SetIndexBuffer(1, anchorCloseBuf);
   SetIndexBuffer(2, bullBiasBuf);
   SetIndexBuffer(3, bearBiasBuf);
   SetIndexBuffer(4, bullConfirmBuf);
   SetIndexBuffer(5, bearConfirmBuf);
   // Binding resets indexing; set series order AFTER SetIndexBuffer.
   ArraySetAsSeries(anchorHighBuf, true);
   ArraySetAsSeries(anchorCloseBuf, true);
   ArraySetAsSeries(bullBiasBuf, true);
   ArraySetAsSeries(bearBiasBuf, true);
   ArraySetAsSeries(bullConfirmBuf, true);
   ArraySetAsSeries(bearConfirmBuf, true);

   SetIndexStyle(0, DRAW_LINE, STYLE_SOLID, 2, ChannelHighColor);
   SetIndexStyle(1, DRAW_LINE, STYLE_SOLID, 2, ChannelCloseColor);
   SetIndexStyle(2, ShowBiasLevels ? DRAW_LINE : DRAW_NONE, STYLE_DASH, 1, BullGuideColor);
   SetIndexStyle(3, ShowBiasLevels ? DRAW_LINE : DRAW_NONE, STYLE_DASH, 1, BearGuideColor);
   SetIndexStyle(4, ShowConfirmationLevels ? DRAW_LINE : DRAW_NONE, STYLE_DOT, 1, BullGuideColor);
   SetIndexStyle(5, ShowConfirmationLevels ? DRAW_LINE : DRAW_NONE, STYLE_DOT, 1, BearGuideColor);

   SetIndexLabel(0, "Anchor High EMA");
   SetIndexLabel(1, "Anchor Close EMA");
   SetIndexLabel(2, "Bull bias: close ABOVE");
   SetIndexLabel(3, "Bear bias: close BELOW");
   SetIndexLabel(4, "Bull confirmation: high AT/ABOVE");
   SetIndexLabel(5, "Bear confirmation: low AT/BELOW");
   for (int i = 0; i < 6; i++)
   {
      SetIndexEmptyValue(i, EMPTY_VALUE);
      SetIndexDrawBegin(i, AnchorEmaLen - 1);
   }
   IndicatorDigits(Digits);
   IndicatorShortName("PB-EMA Grid Channel (" + IntegerToString(AnchorEmaLen) + ")");
   // Reserve a namespace on this chart so multiple copies clean up only their own objects.
   int instance = 0;
   do
   {
      tradeObjectPrefix = "PBGridTrades." + IntegerToString(instance++) + ".";
   }
   while (ObjectFind(0, tradeObjectPrefix + "owner") >= 0);
   if (!ObjectCreate(0, tradeObjectPrefix + "owner", OBJ_LABEL, 0, 0, 0))
      return INIT_FAILED;
   ObjectSetString(0, tradeObjectPrefix + "owner", OBJPROP_TEXT, "");
   ObjectSetInteger(0, tradeObjectPrefix + "owner", OBJPROP_HIDDEN, true);
   if (!EventSetTimer(2))
   {
      Print("PB-EMA Grid Channel: cannot start trade refresh timer, error ", GetLastError());
      return INIT_FAILED;
   }
   RefreshTradeObjects();
   return INIT_SUCCEEDED;
}

int OnCalculate(const int rates_total,
                const int prev_calculated,
                const datetime &time[],
                const double &open[],
                const double &high[],
                const double &low[],
                const double &close[],
                const long &tick_volume[],
                const long &volume[],
                const int &spread[])
{
   bool reset = (prev_calculated <= 0 || prev_calculated > rates_total);
   if (reset)
   {
      ArrayInitialize(anchorHighBuf, EMPTY_VALUE);
      ArrayInitialize(anchorCloseBuf, EMPTY_VALUE);
      ArrayInitialize(bullBiasBuf, EMPTY_VALUE);
      ArrayInitialize(bearBiasBuf, EMPTY_VALUE);
      ArrayInitialize(bullConfirmBuf, EMPTY_VALUE);
      ArrayInitialize(bearConfirmBuf, EMPTY_VALUE);
   }
   if (rates_total < AnchorEmaLen)
      return 0;

   // Recalculate bar 0 each tick and the just-closed bar on a new candle.
   // A history refresh (prev_calculated=0) rebuilds all available values.
   int oldest = rates_total - AnchorEmaLen;
   int limit = reset ? oldest : MathMin(oldest, rates_total - prev_calculated);
   for (int shift = limit; shift >= 0; shift--)
   {
      // Identical symbol, timeframe, EMA method, price sources and shift to EA.
      double anchorHigh = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, shift);
      double anchorClose = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, shift);
      double top = MathMax(anchorHigh, anchorClose);
      double bottom = MathMin(anchorHigh, anchorClose);
      anchorHighBuf[shift] = anchorHigh;
      anchorCloseBuf[shift] = anchorClose;
      bullBiasBuf[shift] = top + BiasChangeMinPipsLong * SpecPipSize;
      bearBiasBuf[shift] = bottom - BiasChangeMinPipsShort * SpecPipSize;
      bullConfirmBuf[shift] = top + SpecMinConfirmPipsLong * SpecPipSize;
      bearConfirmBuf[shift] = bottom - SpecMinConfirmPipsShort * SpecPipSize;
   }
   return rates_total;
}
