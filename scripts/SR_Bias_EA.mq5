//+------------------------------------------------------------------+
//| SR_Bias_EA.mq5                                                    |
//| Self-contained MT5 EA for XAUUSD / FX majors.                     |
//| Bias: EMA trend alignment (optionally confirmed on a higher       |
//|       timeframe). Structure: fractal-based support/resistance     |
//|       zones. Entries: pullback-to-level rejection OR breakout,    |
//|       both gated by bias. Risk: ATR-based SL/TP refined by the    |
//|       next opposing S/R level, equity-risk position sizing,       |
//|       break-even + ATR trailing stop, spread/session/daily-loss   |
//|       guards. One position per symbol+magic at a time.            |
//+------------------------------------------------------------------+
#property copyright "Midas Fate"
#property version   "1.00"
#property description "Support/Resistance + Trend Bias auto-trading EA (XAUUSD & FX)"

#include <Trade/Trade.mqh>

CTrade trade;

//====================================================================
// INPUTS
//====================================================================

input ENUM_TIMEFRAMES InpTimeframe          = PERIOD_M15;

// --- Bias (trend) ---
input int      InpEMAFastPeriod             = 50;
input int      InpEMASlowPeriod             = 200;
input double   InpBiasMinSeparationPips     = 200.0; // min EMA gap to call a trend (avoids chop) - tuned for XAUUSD ($2)
input bool     InpUseHTFBiasFilter          = true;
input ENUM_TIMEFRAMES InpHTFTimeframe       = PERIOD_H4;
input int      InpHTFEMAPeriod              = 200;
input bool     InpUseMacroTrendFilter       = false; // require Daily trend agreement too - filters countertrend shorts/longs
input ENUM_TIMEFRAMES InpMacroTimeframe     = PERIOD_D1;
input int      InpMacroEMAPeriod            = 50;

// --- Support / Resistance structure ---
input int      InpFractalWidth              = 3;     // bars each side for a swing high/low - tuned for XAUUSD
input int      InpSRLookbackBars            = 300;
input double   InpSRZonePips                = 400.0;  // merge/tolerance distance for a level - tuned for XAUUSD ($4)
input int      InpMaxSRLevels               = 20;

// --- Entries ---
input bool     InpEnablePullbackEntries     = true;
input bool     InpEnableBreakoutEntries     = true;
input double   InpSRBufferPips              = 120.0;  // confirmation buffer beyond a level - tuned for XAUUSD ($1.20)

// --- Risk / SL-TP ---
input double   InpRiskPercent               = 0.5;    // % of equity risked per trade - tuned for XAUUSD
input int      InpATRPeriod                 = 14;
input double   InpATRSLMultiplier           = 1.5;
input double   InpATRTPMultiplier           = 3.0;
input double   InpMinRewardRiskRatio        = 1.5;
input double   InpFixedLot                  = 0.0;    // >0 overrides risk-based sizing

// --- Trade management ---
input bool     InpUseBreakEven              = true;
input double   InpBreakEvenTriggerPips      = 450.0;  // tuned for XAUUSD ($4.50)
input double   InpBreakEvenOffsetPips       = 100.0;  // tuned for XAUUSD ($1)
input bool     InpUseTrailingStop           = true;
input double   InpTrailingATRMultiplier     = 2.5;    // loosened - 1.5 was clipping winners before TP
input double   InpTrailingStepPips          = 150.0;  // tuned for XAUUSD ($1.50)

// --- Filters / safety ---
input double   InpMaxSpreadPips             = 50.0;   // tuned for XAUUSD ($0.50)
input bool     InpUseSessionFilter          = false;
input int      InpSessionStartHour          = 7;       // broker server time
input int      InpSessionEndHour            = 20;
input bool     InpUseDailyLossLimit         = true;
input double   InpMaxDailyLossPercent       = 2.0;    // tuned for XAUUSD
input bool     InpAllowNewTrades            = true;

// --- Execution ---
input long     InpMagic                     = 20260921;
input int      InpDeviationPoints           = 30;
input bool     InpVerboseLog                = true;

//====================================================================
// GLOBALS
//====================================================================

enum BiasDir { BIAS_NONE = 0, BIAS_BUY = 1, BIAS_SELL = -1 };

int emaFastHandle = INVALID_HANDLE;
int emaSlowHandle = INVALID_HANDLE;
int htfEmaHandle  = INVALID_HANDLE;
int macroEmaHandle = INVALID_HANDLE;
int atrHandle     = INVALID_HANDLE;

datetime g_lastBarTime     = 0;
datetime g_currentDay      = 0;
double   g_dailyStartEquity = 0.0;

double g_supportLevels[];
double g_resistanceLevels[];

//====================================================================
// LIFECYCLE
//====================================================================

int OnInit()
{
   emaFastHandle = iMA(_Symbol, InpTimeframe, InpEMAFastPeriod, 0, MODE_EMA, PRICE_CLOSE);
   emaSlowHandle = iMA(_Symbol, InpTimeframe, InpEMASlowPeriod, 0, MODE_EMA, PRICE_CLOSE);
   atrHandle     = iATR(_Symbol, InpTimeframe, InpATRPeriod);

   if(InpUseHTFBiasFilter)
      htfEmaHandle = iMA(_Symbol, InpHTFTimeframe, InpHTFEMAPeriod, 0, MODE_EMA, PRICE_CLOSE);
   if(InpUseMacroTrendFilter)
      macroEmaHandle = iMA(_Symbol, InpMacroTimeframe, InpMacroEMAPeriod, 0, MODE_EMA, PRICE_CLOSE);

   if(emaFastHandle==INVALID_HANDLE || emaSlowHandle==INVALID_HANDLE || atrHandle==INVALID_HANDLE ||
      (InpUseHTFBiasFilter && htfEmaHandle==INVALID_HANDLE) ||
      (InpUseMacroTrendFilter && macroEmaHandle==INVALID_HANDLE))
   {
      Print("[SR_Bias_EA] Failed to create indicator handle(s).");
      return(INIT_FAILED);
   }

   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpDeviationPoints);

   ArrayResize(g_supportLevels, 0);
   ArrayResize(g_resistanceLevels, 0);

   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason)
{
   if(emaFastHandle!=INVALID_HANDLE) IndicatorRelease(emaFastHandle);
   if(emaSlowHandle!=INVALID_HANDLE) IndicatorRelease(emaSlowHandle);
   if(htfEmaHandle!=INVALID_HANDLE)  IndicatorRelease(htfEmaHandle);
   if(macroEmaHandle!=INVALID_HANDLE) IndicatorRelease(macroEmaHandle);
   if(atrHandle!=INVALID_HANDLE)     IndicatorRelease(atrHandle);
}

void OnTick()
{
   datetime barTime = iTime(_Symbol, InpTimeframe, 0);
   if(barTime!=g_lastBarTime)
   {
      g_lastBarTime = barTime;
      UpdateSRLevels();
      CheckForEntry();
   }
   ManageOpenPosition();
}

//====================================================================
// HELPERS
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

bool PositionExists()
{
   if(!PositionSelect(_Symbol)) return(false);
   return((long)PositionGetInteger(POSITION_MAGIC)==InpMagic);
}

bool SpreadTooWide()
{
   double spread = SymbolInfoDouble(_Symbol, SYMBOL_ASK) - SymbolInfoDouble(_Symbol, SYMBOL_BID);
   return(spread > InpMaxSpreadPips*PipSize());
}

bool InSession()
{
   MqlDateTime dt;
   TimeToStruct(TimeCurrent(), dt);
   int h = dt.hour;
   if(InpSessionStartHour<=InpSessionEndHour)
      return(h>=InpSessionStartHour && h<InpSessionEndHour);
   return(h>=InpSessionStartHour || h<InpSessionEndHour); // overnight wrap
}

bool DailyLossLimitHit()
{
   MqlDateTime dt;
   TimeToStruct(TimeCurrent(), dt);
   datetime dayStart = TimeCurrent() - (dt.hour*3600 + dt.min*60 + dt.sec);

   if(dayStart!=g_currentDay)
   {
      g_currentDay = dayStart;
      g_dailyStartEquity = AccountInfoDouble(ACCOUNT_EQUITY);
   }

   if(g_dailyStartEquity<=0) return(false);
   double equity = AccountInfoDouble(ACCOUNT_EQUITY);
   double lossPercent = (g_dailyStartEquity-equity)/g_dailyStartEquity*100.0;
   return(lossPercent>=InpMaxDailyLossPercent);
}

//====================================================================
// BIAS
//====================================================================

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

   BiasDir combinedBias = ltfBias;

   if(InpUseHTFBiasFilter && combinedBias!=BIAS_NONE)
   {
      double htfEma = GetBufferValue(htfEmaHandle, 1);
      if(htfEma!=EMPTY_VALUE)
      {
         double htfClose = iClose(_Symbol, InpHTFTimeframe, 1);
         BiasDir htfBias = (htfClose>htfEma) ? BIAS_BUY : (htfClose<htfEma ? BIAS_SELL : BIAS_NONE);
         // require both timeframes to agree, otherwise stand aside
         combinedBias = (combinedBias==htfBias) ? combinedBias : BIAS_NONE;
      }
   }

   if(InpUseMacroTrendFilter && combinedBias!=BIAS_NONE)
   {
      double macroEma = GetBufferValue(macroEmaHandle, 1);
      if(macroEma!=EMPTY_VALUE)
      {
         double macroClose = iClose(_Symbol, InpMacroTimeframe, 1);
         BiasDir macroBias = (macroClose>macroEma) ? BIAS_BUY : (macroClose<macroEma ? BIAS_SELL : BIAS_NONE);
         // don't fight the dominant Daily trend, otherwise stand aside
         combinedBias = (combinedBias==macroBias) ? combinedBias : BIAS_NONE;
      }
   }

   return(combinedBias);
}

//====================================================================
// SUPPORT / RESISTANCE
//====================================================================

void AddLevel(double &levels[], double price)
{
   double tol = InpSRZonePips*PipSize();
   for(int i=0; i<ArraySize(levels); i++)
      if(MathAbs(levels[i]-price)<=tol) return; // already covered by an existing zone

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
   int limit = MathMin(InpSRLookbackBars, iBars(_Symbol, InpTimeframe)-w-2);

   for(int i=w+1; i<limit; i++)
   {
      double h = iHigh(_Symbol, InpTimeframe, i);
      bool isHigh = true;
      for(int k=1; k<=w; k++)
         if(iHigh(_Symbol, InpTimeframe, i-k)>=h || iHigh(_Symbol, InpTimeframe, i+k)>=h) { isHigh=false; break; }
      if(isHigh) AddLevel(g_resistanceLevels, h);

      double l = iLow(_Symbol, InpTimeframe, i);
      bool isLow = true;
      for(int k=1; k<=w; k++)
         if(iLow(_Symbol, InpTimeframe, i-k)<=l || iLow(_Symbol, InpTimeframe, i+k)<=l) { isLow=false; break; }
      if(isLow) AddLevel(g_supportLevels, l);
   }
}

//====================================================================
// SIZING & STOPS
//====================================================================

double CalculateLotSize(double slDistancePrice)
{
   if(slDistancePrice<=0) return(0.0);

   double equity    = AccountInfoDouble(ACCOUNT_EQUITY);
   double riskMoney = equity*InpRiskPercent/100.0;
   double tickValue = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double tickSize   = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tickValue<=0 || tickSize<=0) return(0.0);

   double valuePerPriceUnit = tickValue/tickSize;
   double lossPerLot = slDistancePrice*valuePerPriceUnit;
   if(lossPerLot<=0) return(0.0);

   double lot = riskMoney/lossPerLot;

   double lotStep = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double lotMin  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double lotMax  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   if(lotStep<=0) lotStep = 0.01;

   lot = MathFloor(lot/lotStep)*lotStep;
   lot = MathMax(lotMin, MathMin(lotMax, lot));
   return(NormalizeDouble(lot, 2));
}

void ClampStopsToBrokerMin(ENUM_ORDER_TYPE type, double price, double &sl, double &tp)
{
   long stopsLevelPoints = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL);
   double minDist = stopsLevelPoints*_Point;
   if(minDist<=0) return;

   if(type==ORDER_TYPE_BUY)
   {
      if(price-sl<minDist) sl = price-minDist;
      if(tp-price<minDist) tp = price+minDist;
   }
   else
   {
      if(sl-price<minDist) sl = price+minDist;
      if(price-tp<minDist) tp = price-minDist;
   }
}

//====================================================================
// ENTRIES
//====================================================================

void EnterTrade(ENUM_ORDER_TYPE type, double atr, double srAnchor)
{
   double pip   = PipSize();
   double price = (type==ORDER_TYPE_BUY) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double atrDist = atr*InpATRSLMultiplier;
   double sl, tp;

   if(type==ORDER_TYPE_BUY)
   {
      sl = (srAnchor>0) ? (srAnchor - InpSRBufferPips*pip) : (price-atrDist);
      if(sl>=price) sl = price-atrDist; // safety net if the anchor ended up on the wrong side
      double riskDist = price-sl;
      double tpDist = MathMax(riskDist*InpMinRewardRiskRatio, atr*InpATRTPMultiplier);
      tp = price+tpDist;

      // never let the S/R override cut TP below the configured reward:risk floor
      double nextRes = FindNearestAbove(g_resistanceLevels, price+pip);
      if(nextRes>0 && nextRes>price+riskDist*InpMinRewardRiskRatio && nextRes<tp) tp = nextRes;
   }
   else
   {
      sl = (srAnchor>0) ? (srAnchor + InpSRBufferPips*pip) : (price+atrDist);
      if(sl<=price) sl = price+atrDist;
      double riskDist = sl-price;
      double tpDist = MathMax(riskDist*InpMinRewardRiskRatio, atr*InpATRTPMultiplier);
      tp = price-tpDist;

      double nextSup = FindNearestBelow(g_supportLevels, price-pip);
      if(nextSup>0 && nextSup<price-riskDist*InpMinRewardRiskRatio && nextSup>tp) tp = nextSup;
   }

   ClampStopsToBrokerMin(type, price, sl, tp);
   sl = NormalizeDouble(sl, _Digits);
   tp = NormalizeDouble(tp, _Digits);

   double riskDistance = MathAbs(price-sl);
   double lot = (InpFixedLot>0) ? InpFixedLot : CalculateLotSize(riskDistance);
   if(lot<=0)
   {
      if(InpVerboseLog) Print("[SR_Bias_EA] Skipped entry: computed lot size <= 0.");
      return;
   }

   bool ok = (type==ORDER_TYPE_BUY)
      ? trade.Buy(lot, _Symbol, price, sl, tp, "SR_Bias_EA")
      : trade.Sell(lot, _Symbol, price, sl, tp, "SR_Bias_EA");

   if(InpVerboseLog)
      PrintFormat("[SR_Bias_EA] %s lot=%.2f price=%.5f sl=%.5f tp=%.5f ok=%s ret=%d",
                  (type==ORDER_TYPE_BUY?"BUY":"SELL"), lot, price, sl, tp, ok?"true":"false", trade.ResultRetcode());
}

void CheckForEntry()
{
   if(!InpAllowNewTrades) return;
   if(PositionExists()) return;
   if(SpreadTooWide()) return;
   if(InpUseSessionFilter && !InSession()) return;
   if(InpUseDailyLossLimit && DailyLossLimitHit()) return;

   BiasDir bias = GetBias();
   if(bias==BIAS_NONE) return;

   double atr = GetBufferValue(atrHandle, 1);
   if(atr==EMPTY_VALUE || atr<=0) return;

   double close1 = iClose(_Symbol, InpTimeframe, 1);
   double open1  = iOpen(_Symbol, InpTimeframe, 1);
   double high1  = iHigh(_Symbol, InpTimeframe, 1);
   double low1   = iLow(_Symbol, InpTimeframe, 1);
   double close2 = iClose(_Symbol, InpTimeframe, 2);

   double tol    = InpSRZonePips*PipSize();
   double bufDist = InpSRBufferPips*PipSize();

   if(bias==BIAS_BUY)
   {
      if(InpEnablePullbackEntries)
      {
         double support = FindNearestBelow(g_supportLevels, close1+tol);
         // price dipped into the support zone and closed back above it, bullish
         if(support>0 && low1<=support+tol && close1>support && close1>open1)
         {
            EnterTrade(ORDER_TYPE_BUY, atr, support);
            return;
         }
      }
      if(InpEnableBreakoutEntries)
      {
         double resistance = FindNearestAbove(g_resistanceLevels, close1-tol);
         // clean close through resistance confirms a breakout in the bias direction
         if(resistance>0 && close2<=resistance && close1>resistance+bufDist)
         {
            EnterTrade(ORDER_TYPE_BUY, atr, 0.0);
            return;
         }
      }
   }
   else // BIAS_SELL
   {
      if(InpEnablePullbackEntries)
      {
         double resistance = FindNearestAbove(g_resistanceLevels, close1-tol);
         if(resistance>0 && high1>=resistance-tol && close1<resistance && close1<open1)
         {
            EnterTrade(ORDER_TYPE_SELL, atr, resistance);
            return;
         }
      }
      if(InpEnableBreakoutEntries)
      {
         double support = FindNearestBelow(g_supportLevels, close1+tol);
         if(support>0 && close2>=support && close1<support-bufDist)
         {
            EnterTrade(ORDER_TYPE_SELL, atr, 0.0);
            return;
         }
      }
   }
}

//====================================================================
// POSITION MANAGEMENT (break-even + ATR trailing stop)
//====================================================================

void ApplyBreakEven(ulong ticket, ENUM_POSITION_TYPE ptype, double openPrice, double price, double pip)
{
   if(!InpUseBreakEven) return;

   double profitPips = (ptype==POSITION_TYPE_BUY) ? (price-openPrice)/pip : (openPrice-price)/pip;
   if(profitPips<InpBreakEvenTriggerPips) return;

   double curSL = PositionGetDouble(POSITION_SL);
   double curTP = PositionGetDouble(POSITION_TP);
   double beSL  = (ptype==POSITION_TYPE_BUY) ? openPrice+InpBreakEvenOffsetPips*pip : openPrice-InpBreakEvenOffsetPips*pip;

   bool improves = (ptype==POSITION_TYPE_BUY) ? (curSL<beSL) : (curSL==0 || curSL>beSL);
   if(improves)
      trade.PositionModify(ticket, NormalizeDouble(beSL, _Digits), curTP);
}

void ApplyTrailingStop(ulong ticket, ENUM_POSITION_TYPE ptype, double openPrice, double price, double pip)
{
   if(!InpUseTrailingStop) return;

   double atr = GetBufferValue(atrHandle, 0);
   if(atr==EMPTY_VALUE || atr<=0) return;

   double dist = atr*InpTrailingATRMultiplier;
   double candidate = (ptype==POSITION_TYPE_BUY) ? price-dist : price+dist;
   double curSL = PositionGetDouble(POSITION_SL); // re-read in case break-even just moved it
   double curTP = PositionGetDouble(POSITION_TP);

   if(ptype==POSITION_TYPE_BUY)
   {
      if(candidate<=openPrice) return; // don't trail behind entry, break-even already covers that
      bool improves = (curSL==0) || (candidate>curSL+InpTrailingStepPips*pip);
      if(improves) trade.PositionModify(ticket, NormalizeDouble(candidate, _Digits), curTP);
   }
   else
   {
      if(candidate>=openPrice) return;
      bool improves = (curSL==0) || (candidate<curSL-InpTrailingStepPips*pip);
      if(improves) trade.PositionModify(ticket, NormalizeDouble(candidate, _Digits), curTP);
   }
}

void ManageOpenPosition()
{
   if(!PositionSelect(_Symbol)) return;
   if((long)PositionGetInteger(POSITION_MAGIC)!=InpMagic) return;

   ulong ticket = (ulong)PositionGetInteger(POSITION_TICKET);
   ENUM_POSITION_TYPE ptype = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE);
   double openPrice = PositionGetDouble(POSITION_PRICE_OPEN);
   double pip = PipSize();
   double price = (ptype==POSITION_TYPE_BUY) ? SymbolInfoDouble(_Symbol, SYMBOL_BID) : SymbolInfoDouble(_Symbol, SYMBOL_ASK);

   ApplyBreakEven(ticket, ptype, openPrice, price, pip);
   ApplyTrailingStop(ticket, ptype, openPrice, price, pip);
}
