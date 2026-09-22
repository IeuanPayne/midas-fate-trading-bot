//+------------------------------------------------------------------+
//| SR_Bias_Indicator.mq5                                             |
//| Visual companion to SR_Bias_EA.mq5 - same bias/S-R/signal logic,  |
//| draw-only (no trading). Attach to the SAME symbol+timeframe as    |
//| the EA's InpTimeframe so the picture matches what it's acting on. |
//| EMA lines are backfilled over full history; S/R zones and signal |
//| arrows only reflect state from the moment the indicator is       |
//| attached onward (matches the EA, which has no historical memory).|
//+------------------------------------------------------------------+
#property copyright "Midas Fate"
#property version   "1.00"
#property description "Draw-only companion to SR_Bias_EA.mq5: bias EMAs, live S/R zones, entry signal arrows"

#property indicator_chart_window
#property indicator_buffers 4
#property indicator_plots   4

#property indicator_label1  "EMA Fast"
#property indicator_type1   DRAW_LINE
#property indicator_color1  clrDodgerBlue
#property indicator_width1  1

#property indicator_label2  "EMA Slow"
#property indicator_type2   DRAW_LINE
#property indicator_color2  clrOrange
#property indicator_width2  2

#property indicator_label3  "Bias Buy Signal"
#property indicator_type3   DRAW_ARROW
#property indicator_color3  clrLime
#property indicator_width3  2

#property indicator_label4  "Bias Sell Signal"
#property indicator_type4   DRAW_ARROW
#property indicator_color4  clrRed
#property indicator_width4  2

//====================================================================
// INPUTS - mirror SR_Bias_EA.mq5 so the picture matches the EA's logic
//====================================================================

input int      InpEMAFastPeriod          = 50;
input int      InpEMASlowPeriod          = 200;
input double   InpBiasMinSeparationPips  = 200.0; // tuned for XAUUSD ($2)
input bool     InpUseHTFBiasFilter       = true;
input ENUM_TIMEFRAMES InpHTFTimeframe    = PERIOD_H4;
input int      InpHTFEMAPeriod           = 200;

input int      InpFractalWidth           = 3;     // tuned for XAUUSD
input int      InpSRLookbackBars         = 300;
input double   InpSRZonePips             = 400.0; // tuned for XAUUSD ($4)
input int      InpMaxSRLevels            = 20;

input bool     InpEnablePullbackSignals  = true;
input bool     InpEnableBreakoutSignals  = true;
input double   InpSRBufferPips           = 120.0; // tuned for XAUUSD ($1.20)
input int      InpATRPeriod              = 14;

input bool     InpShowSRZones            = true;
input bool     InpShowBiasLabel          = true;
input color    InpSupportColor           = clrLimeGreen;
input color    InpResistanceColor        = clrTomato;

//====================================================================
// GLOBALS
//====================================================================

double bufEmaFast[];
double bufEmaSlow[];
double bufBuyArrow[];
double bufSellArrow[];

int emaFastHandle = INVALID_HANDLE;
int emaSlowHandle = INVALID_HANDLE;
int htfEmaHandle  = INVALID_HANDLE;
int atrHandle     = INVALID_HANDLE;

datetime g_lastBarTime = 0;
double g_supportLevels[];
double g_resistanceLevels[];

#define OBJ_PREFIX "SRB_"

enum BiasDir { BIAS_NONE = 0, BIAS_BUY = 1, BIAS_SELL = -1 };

//====================================================================
// LIFECYCLE
//====================================================================

int OnInit()
{
   SetIndexBuffer(0, bufEmaFast, INDICATOR_DATA);
   SetIndexBuffer(1, bufEmaSlow, INDICATOR_DATA);
   SetIndexBuffer(2, bufBuyArrow, INDICATOR_DATA);
   SetIndexBuffer(3, bufSellArrow, INDICATOR_DATA);

   PlotIndexSetInteger(2, PLOT_ARROW, 233);
   PlotIndexSetInteger(3, PLOT_ARROW, 234);
   PlotIndexSetDouble(2, PLOT_EMPTY_VALUE, EMPTY_VALUE);
   PlotIndexSetDouble(3, PLOT_EMPTY_VALUE, EMPTY_VALUE);

   emaFastHandle = iMA(_Symbol, PERIOD_CURRENT, InpEMAFastPeriod, 0, MODE_EMA, PRICE_CLOSE);
   emaSlowHandle = iMA(_Symbol, PERIOD_CURRENT, InpEMASlowPeriod, 0, MODE_EMA, PRICE_CLOSE);
   atrHandle     = iATR(_Symbol, PERIOD_CURRENT, InpATRPeriod);
   if(InpUseHTFBiasFilter)
      htfEmaHandle = iMA(_Symbol, InpHTFTimeframe, InpHTFEMAPeriod, 0, MODE_EMA, PRICE_CLOSE);

   if(emaFastHandle==INVALID_HANDLE || emaSlowHandle==INVALID_HANDLE || atrHandle==INVALID_HANDLE ||
      (InpUseHTFBiasFilter && htfEmaHandle==INVALID_HANDLE))
   {
      Print("[SR_Bias_Indicator] Failed to create indicator handle(s).");
      return(INIT_FAILED);
   }

   ArrayResize(g_supportLevels, 0);
   ArrayResize(g_resistanceLevels, 0);
   IndicatorSetString(INDICATOR_SHORTNAME, "SR_Bias_Indicator");
   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason)
{
   if(emaFastHandle!=INVALID_HANDLE) IndicatorRelease(emaFastHandle);
   if(emaSlowHandle!=INVALID_HANDLE) IndicatorRelease(emaSlowHandle);
   if(htfEmaHandle!=INVALID_HANDLE)  IndicatorRelease(htfEmaHandle);
   if(atrHandle!=INVALID_HANDLE)     IndicatorRelease(atrHandle);
   ObjectsDeleteAll(0, OBJ_PREFIX);
}

//====================================================================
// HELPERS (identical semantics to SR_Bias_EA.mq5)
//====================================================================

double PipSize()
{
   int d = (int)_Digits;
   if(d==3 || d==5) return(10*_Point);
   return(_Point);
}

double GetBufferValue(int handle, int shift)
{
   double buf[];
   ArraySetAsSeries(buf, true);
   if(CopyBuffer(handle, 0, shift, 1, buf)<=0) return(EMPTY_VALUE);
   return(buf[0]);
}

BiasDir GetBias()
{
   double emaFast = GetBufferValue(emaFastHandle, 1);
   double emaSlow = GetBufferValue(emaSlowHandle, 1);
   if(emaFast==EMPTY_VALUE || emaSlow==EMPTY_VALUE) return(BIAS_NONE);

   double sep = MathAbs(emaFast-emaSlow);
   double minSep = InpBiasMinSeparationPips*PipSize();

   BiasDir ltfBias = BIAS_NONE;
   if(sep>=minSep)
      ltfBias = (emaFast>emaSlow) ? BIAS_BUY : BIAS_SELL;

   if(!InpUseHTFBiasFilter) return(ltfBias);
   if(ltfBias==BIAS_NONE) return(BIAS_NONE);

   double htfEma = GetBufferValue(htfEmaHandle, 1);
   if(htfEma==EMPTY_VALUE) return(ltfBias);

   double htfClose = iClose(_Symbol, InpHTFTimeframe, 1);
   BiasDir htfBias = (htfClose>htfEma) ? BIAS_BUY : (htfClose<htfEma ? BIAS_SELL : BIAS_NONE);

   return(ltfBias==htfBias ? ltfBias : BIAS_NONE);
}

void AddLevel(double &levels[], double price)
{
   double tol = InpSRZonePips*PipSize();
   for(int i=0; i<ArraySize(levels); i++)
      if(MathAbs(levels[i]-price)<=tol) return;

   int n = ArraySize(levels);
   if(n>=InpMaxSRLevels) return;
   ArrayResize(levels, n+1);
   levels[n] = price;
}

double FindNearestBelow(double &levels[], double price)
{
   double best = 0.0;
   bool found = false;
   for(int i=0; i<ArraySize(levels); i++)
      if(levels[i]<=price && (!found || levels[i]>best)) { best=levels[i]; found=true; }
   return(found ? best : 0.0);
}

double FindNearestAbove(double &levels[], double price)
{
   double best = 0.0;
   bool found = false;
   for(int i=0; i<ArraySize(levels); i++)
      if(levels[i]>=price && (!found || levels[i]<best)) { best=levels[i]; found=true; }
   return(found ? best : 0.0);
}

void UpdateSRLevels()
{
   ArrayResize(g_supportLevels, 0);
   ArrayResize(g_resistanceLevels, 0);

   int w = InpFractalWidth;
   int limit = MathMin(InpSRLookbackBars, iBars(_Symbol, PERIOD_CURRENT)-w-2);

   for(int i=w+1; i<limit; i++)
   {
      double h = iHigh(_Symbol, PERIOD_CURRENT, i);
      bool isHigh = true;
      for(int k=1; k<=w; k++)
         if(iHigh(_Symbol, PERIOD_CURRENT, i-k)>=h || iHigh(_Symbol, PERIOD_CURRENT, i+k)>=h) { isHigh=false; break; }
      if(isHigh) AddLevel(g_resistanceLevels, h);

      double l = iLow(_Symbol, PERIOD_CURRENT, i);
      bool isLow = true;
      for(int k=1; k<=w; k++)
         if(iLow(_Symbol, PERIOD_CURRENT, i-k)<=l || iLow(_Symbol, PERIOD_CURRENT, i+k)<=l) { isLow=false; break; }
      if(isLow) AddLevel(g_supportLevels, l);
   }
}

//====================================================================
// DRAWING
//====================================================================

void DrawSRZones()
{
   ObjectsDeleteAll(0, OBJ_PREFIX"Sup_");
   ObjectsDeleteAll(0, OBJ_PREFIX"Res_");
   if(!InpShowSRZones) return;

   for(int i=0; i<ArraySize(g_supportLevels); i++)
   {
      string name = OBJ_PREFIX"Sup_"+IntegerToString(i);
      ObjectCreate(0, name, OBJ_HLINE, 0, 0, g_supportLevels[i]);
      ObjectSetInteger(0, name, OBJPROP_COLOR, InpSupportColor);
      ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_DOT);
      ObjectSetInteger(0, name, OBJPROP_BACK, true);
      ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   }
   for(int i=0; i<ArraySize(g_resistanceLevels); i++)
   {
      string name = OBJ_PREFIX"Res_"+IntegerToString(i);
      ObjectCreate(0, name, OBJ_HLINE, 0, 0, g_resistanceLevels[i]);
      ObjectSetInteger(0, name, OBJPROP_COLOR, InpResistanceColor);
      ObjectSetInteger(0, name, OBJPROP_STYLE, STYLE_DOT);
      ObjectSetInteger(0, name, OBJPROP_BACK, true);
      ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   }
}

void UpdateBiasLabel(BiasDir bias)
{
   if(!InpShowBiasLabel) return;

   string name = OBJ_PREFIX"BiasLabel";
   string text;
   color clr;
   if(bias==BIAS_BUY)       { text="SR-Bias EA view: BUY BIAS";               clr=clrLime;   }
   else if(bias==BIAS_SELL) { text="SR-Bias EA view: SELL BIAS";              clr=clrRed;    }
   else                     { text="SR-Bias EA view: NEUTRAL (standing aside)"; clr=clrSilver; }

   if(ObjectFind(0, name)<0)
   {
      ObjectCreate(0, name, OBJ_LABEL, 0, 0, 0);
      ObjectSetInteger(0, name, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, name, OBJPROP_XDISTANCE, 10);
      ObjectSetInteger(0, name, OBJPROP_YDISTANCE, 20);
      ObjectSetInteger(0, name, OBJPROP_FONTSIZE, 10);
      ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   }
   ObjectSetString(0, name, OBJPROP_TEXT, text);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
}

// same pullback/breakout tests as CheckForEntry() in SR_Bias_EA.mq5, draw-only
void CheckAndPlotSignal(BiasDir bias, int barIdx)
{
   double close1 = iClose(_Symbol, PERIOD_CURRENT, 1);
   double open1  = iOpen(_Symbol, PERIOD_CURRENT, 1);
   double high1  = iHigh(_Symbol, PERIOD_CURRENT, 1);
   double low1   = iLow(_Symbol, PERIOD_CURRENT, 1);
   double close2 = iClose(_Symbol, PERIOD_CURRENT, 2);

   double tol     = InpSRZonePips*PipSize();
   double bufDist = InpSRBufferPips*PipSize();
   double atr     = GetBufferValue(atrHandle, 1);
   double offset  = (atr!=EMPTY_VALUE && atr>0) ? atr*0.3 : 10*_Point;

   bool buySignal = false, sellSignal = false;

   if(bias==BIAS_BUY)
   {
      if(InpEnablePullbackSignals)
      {
         double support = FindNearestBelow(g_supportLevels, close1+tol);
         if(support>0 && low1<=support+tol && close1>support && close1>open1) buySignal = true;
      }
      if(!buySignal && InpEnableBreakoutSignals)
      {
         double resistance = FindNearestAbove(g_resistanceLevels, close1-tol);
         if(resistance>0 && close2<=resistance && close1>resistance+bufDist) buySignal = true;
      }
   }
   else if(bias==BIAS_SELL)
   {
      if(InpEnablePullbackSignals)
      {
         double resistance = FindNearestAbove(g_resistanceLevels, close1-tol);
         if(resistance>0 && high1>=resistance-tol && close1<resistance && close1<open1) sellSignal = true;
      }
      if(!sellSignal && InpEnableBreakoutSignals)
      {
         double support = FindNearestBelow(g_supportLevels, close1+tol);
         if(support>0 && close2>=support && close1<support-bufDist) sellSignal = true;
      }
   }

   if(buySignal)  bufBuyArrow[barIdx]  = low1-offset;
   if(sellSignal) bufSellArrow[barIdx] = high1+offset;
}

//====================================================================
// MAIN
//====================================================================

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
   if(rates_total<InpEMASlowPeriod+2) return(0);
   if(BarsCalculated(emaFastHandle)<rates_total || BarsCalculated(emaSlowHandle)<rates_total) return(0);

   double fastArr[], slowArr[];
   ArraySetAsSeries(fastArr, false);
   ArraySetAsSeries(slowArr, false);
   if(CopyBuffer(emaFastHandle, 0, 0, rates_total, fastArr)<=0) return(0);
   if(CopyBuffer(emaSlowHandle, 0, 0, rates_total, slowArr)<=0) return(0);

   if(prev_calculated==0)
   {
      ArrayInitialize(bufBuyArrow, EMPTY_VALUE);
      ArrayInitialize(bufSellArrow, EMPTY_VALUE);
   }

   int start = (prev_calculated>1) ? prev_calculated-1 : 0;
   for(int i=start; i<rates_total; i++)
   {
      bufEmaFast[i] = fastArr[i];
      bufEmaSlow[i] = slowArr[i];
   }

   datetime curBarTime = time[rates_total-1];
   if(curBarTime!=g_lastBarTime)
   {
      g_lastBarTime = curBarTime;
      UpdateSRLevels();
      DrawSRZones();

      if(rates_total>=2)
      {
         int lastClosedIdx = rates_total-2;
         bufBuyArrow[lastClosedIdx]  = EMPTY_VALUE;
         bufSellArrow[lastClosedIdx] = EMPTY_VALUE;
         BiasDir bias = GetBias();
         CheckAndPlotSignal(bias, lastClosedIdx);
         UpdateBiasLabel(bias);
      }
   }
   else
   {
      UpdateBiasLabel(GetBias());
   }

   return(rates_total);
}
