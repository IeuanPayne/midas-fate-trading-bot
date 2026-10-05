#property strict
#property description "Self-contained MT4 port of jdehorty's 'Machine Learning: Lorentzian Classification' indicator. Reimplements the Lorentzian KNN entry signal natively and trades it directly with fixed SL/TP + break-even/trailing stop - no TradingView/webhook/Python involved. See the two 'VALIDATE THIS' comments below before trusting this with real money."

// =====================================================================
// ==== ML Model Inputs (mirrors the Pine "General Settings" group) ====
// =====================================================================
input int    NeighborsCount       = 8;     // k in k-NN
input int    MaxBarsBack          = 2000;  // size of the sliding search window (most recent N processed bars)
input bool   IncludeFullHistory   = false; // true = search all available history instead of the MaxBarsBack window
input int    HistoryBarsToScan    = 2500;  // bars replayed on attach to warm up WaveTrend/CCI/Regime state and populate the search pool (must exceed MaxBarsBack)

// Feature set is fixed to the indicator's defaults: f1=RSI, f2=WaveTrend, f3=CCI, f4=ADX, f5=RSI
input int    F1_RsiPeriod         = 14;
input int    F2_WtChannelLen      = 10;
input int    F2_WtAverageLen      = 11;
input int    F3_CciPeriod         = 20;
input int    F4_AdxPeriod         = 20;
input int    F5_RsiPeriod         = 9;

// ================================
// ==== Prediction Filters =========
// ================================
input bool   UseVolatilityFilter  = true;
input bool   UseRegimeFilter      = true;
input double RegimeThreshold      = -0.1;
input bool   UseAdxFilter         = false;
input double AdxFilterThreshold   = 20;
input bool   UseEmaFilter         = false;
input int    EmaPeriod            = 200;
input bool   UseSmaFilter         = false;
input int    SmaPeriod            = 200;

// =====================================================================
// ==== Kernel Regression (entry filter only) =========================
// The original indicator's "dynamic exit" (kernel reversal / 4-bar hold)
// is intentionally NOT ported - per request, exits here are fixed SL/TP
// + break-even/trailing instead. The kernel is only used the same way it
// gates ENTRIES in the source script (isBullish/isBearish).
// =====================================================================
input bool   UseKernelFilter      = true;
input bool   UseKernelSmoothing   = false;
input int    KernelLookback       = 8;   // h
input double KernelRelWeight      = 8.0; // r
input int    KernelRegressionLevel= 25;  // x / startAtBar
input int    KernelLag            = 2;

// ================================
// ==== Trading / Risk ============
// ================================
input int    MagicNumber          = 20261001;
input double LotPer1000Balance    = 0.02;  // lots per 1000 account balance; ignored if FixedLot > 0
input double FixedLot             = 0.0;
input double PipSize              = 0.1;   // 0.1 for XAUUSD-style symbols; use 0.0001 for most FX pairs
input double StopLossPips         = 80.0;
input double TakeProfitPips       = 80.0;
input double BreakEvenTriggerPips = 40.0;  // favorable move required before SL moves to break-even
input double BreakEvenOffsetPips  = 4.0;   // SL is set this far beyond entry once triggered (also the trailing floor)
input bool   UseTrailingStop      = true;
input double TrailingStopPips     = 30.0;  // once triggered, SL trails this far behind price
input int    Slippage             = 5;
input bool   DebugLog             = false;

// ================================
// ==== State ======================
// ================================
double   g_wtNorm[];
double   g_cciNorm[];
bool     g_regimePass[];
int      g_historyLen = 0;
int      g_sigHist[4] = {0,0,0,0}; // [0]=signal[1] ... [3]=signal[4] relative to the bar about to be processed
int      g_barsHeld   = 0;
datetime g_lastBarTime = 0;

int OnInit()
{
   Print("LDC MT4 EA: attached to account ", AccountNumber(), " (", AccountName(), ") on server ", AccountServer());

   int scan = MathMin(Bars - 10, HistoryBarsToScan);
   RebuildChronologicalSeries(scan);

   // Replay closed history (no real trades) so signal/barsHeld state reflects
   // reality instead of starting blank, same pattern as the PB-EMA EAs in this repo.
   int barsToScan = MathMin(Bars - 10, HistoryBarsToScan);
   for (int bar = barsToScan; bar >= 1; bar--)
      ProcessConfirmedBar(bar, false);

   g_lastBarTime = Time[0];
   Print("LDC MT4 EA: backfilled ", barsToScan, " bars - barsHeld=", g_barsHeld,
         " lastSignal=", g_sigHist[0]);

   return (INIT_SUCCEEDED);
}

void OnTick()
{
   if (Time[0] != g_lastBarTime)
   {
      // Bar[1] just closed (bar[0] is the forming one) - rebuild the stateful
      // feature series for the new bar, then evaluate/trade on it.
      RebuildChronologicalSeries(MathMin(Bars - 10, HistoryBarsToScan));
      ProcessConfirmedBar(1, true);
      g_lastBarTime = Time[0];
   }

   ManageBreakEven();
}

// =====================================================================
// ==== Stateful feature series (WaveTrend, CCI-normalize, Regime) ====
// These three depend on running/recursive state carried across the whole
// chart history, unlike RSI/ADX which MT4's iRSI/iADX already compute
// correctly at any shift on demand. Rebuilt fully from scratch on every
// new bar close (cheap - a few thousand float ops) to avoid any risk of
// incremental-state drift between warmup and live updates.
// =====================================================================
void RebuildChronologicalSeries(int limit)
{
   g_historyLen = limit;
   ArrayResize(g_wtNorm, limit + 1);
   ArrayResize(g_cciNorm, limit + 1);
   ArrayResize(g_regimePass, limit + 1);

   double epPrev = 0, dPrev = 0, wt1Prev = 0;
   double wtRing[4]; int wtRingPos = 0;
   double wtHistMin = 1e10, wtHistMax = -1e10;
   double cciHistMin = 1e10, cciHistMax = -1e10;
   double value1Prev = 0, value2Prev = 0, klmfPrev = 0, slopeEmaPrev = 0;
   bool first = true;

   double alphaWt1 = 2.0 / (F2_WtChannelLen + 1.0);
   double alphaWt2 = 2.0 / (F2_WtAverageLen + 1.0);
   double alpha200 = 2.0 / 201.0;

   for (int s = limit; s >= 1; s--)
   {
      double src = iClose(NULL, 0, s);

      // --- f2: WaveTrend ---
      double ep = first ? src : alphaWt1 * src + (1 - alphaWt1) * epPrev;
      double absDiff = MathAbs(src - ep);
      double d = first ? absDiff : alphaWt1 * absDiff + (1 - alphaWt1) * dPrev;
      double ci = (MathAbs(d) > 0.0000001) ? (src - ep) / (0.015 * d) : 0.0;
      double wt1 = first ? ci : alphaWt2 * ci + (1 - alphaWt2) * wt1Prev;
      wtRing[wtRingPos % 4] = wt1; wtRingPos++;
      int ringN = MathMin(wtRingPos, 4);
      double wt2 = 0; for (int k = 0; k < ringN; k++) wt2 += wtRing[k]; wt2 /= ringN;
      double rawWt = wt1 - wt2;
      wtHistMin = MathMin(rawWt, wtHistMin);
      wtHistMax = MathMax(rawWt, wtHistMax);
      g_wtNorm[s] = (wtHistMax - wtHistMin > 0.0000001) ? (rawWt - wtHistMin) / (wtHistMax - wtHistMin) : 0.0;
      epPrev = ep; dPrev = d; wt1Prev = wt1;

      // --- f3: CCI, running-historic normalize ---
      double cci = iCCI(NULL, 0, F3_CciPeriod, PRICE_TYPICAL, s);
      cciHistMin = MathMin(cci, cciHistMin);
      cciHistMax = MathMax(cci, cciHistMax);
      g_cciNorm[s] = (cciHistMax - cciHistMin > 0.0000001) ? (cci - cciHistMin) / (cciHistMax - cciHistMin) : 0.0;

      // --- Regime filter (adaptive Laguerre-style KLMF slope decline) ---
      double srcPrev = iClose(NULL, 0, s + 1);
      double hi = iHigh(NULL, 0, s), lo = iLow(NULL, 0, s);
      double value1 = first ? 0.0 : 0.2 * (src - srcPrev) + 0.8 * value1Prev;
      double value2 = first ? 0.0 : 0.1 * (hi - lo) + 0.8 * value2Prev;
      double omega = (MathAbs(value2) > 0.0000001) ? MathAbs(value1 / value2) : 0.0;
      double underSqrt = MathPow(omega, 4) + 16 * MathPow(omega, 2);
      double alpha = (underSqrt >= 0) ? (-MathPow(omega, 2) + MathSqrt(underSqrt)) / 8.0 : 0.0;
      double klmf = first ? src : alpha * src + (1 - alpha) * klmfPrev;
      double absCurveSlope = first ? 0.0 : MathAbs(klmf - klmfPrev);
      double slopeEma = first ? absCurveSlope : alpha200 * absCurveSlope + (1 - alpha200) * slopeEmaPrev;
      double normalizedSlopeDecline = (MathAbs(slopeEma) > 0.0000001) ? (absCurveSlope - slopeEma) / slopeEma : 0.0;
      g_regimePass[s] = UseRegimeFilter ? (normalizedSlopeDecline >= RegimeThreshold) : true;
      value1Prev = value1; value2Prev = value2; klmfPrev = klmf; slopeEmaPrev = slopeEma;

      first = false;
   }
}

double Rescale(double src, double oldMin, double oldMax, double newMin, double newMax)
{
   double denom = MathMax(oldMax - oldMin, 0.0000000001);
   return newMin + (newMax - newMin) * (src - oldMin) / denom;
}

void GetFeatures(int shift, double &f1, double &f2, double &f3, double &f4, double &f5)
{
   f1 = Rescale(iRSI(NULL, 0, F1_RsiPeriod, PRICE_CLOSE, shift), 0, 100, 0, 1);
   f2 = (shift >= 1 && shift <= g_historyLen) ? g_wtNorm[shift] : 0.0;
   f3 = (shift >= 1 && shift <= g_historyLen) ? g_cciNorm[shift] : 0.0;
   f4 = Rescale(iADX(NULL, 0, F4_AdxPeriod, PRICE_CLOSE, MODE_MAIN, shift), 0, 100, 0, 1);
   f5 = Rescale(iRSI(NULL, 0, F5_RsiPeriod, PRICE_CLOSE, shift), 0, 100, 0, 1);
}

// VALIDATE THIS #1: literal, mechanical translation of the Pine source's
// `y_train_series = src[4] < src[0] ? short : src[4] > src[0] ? long : neutral`,
// paired with GetFeatures() at the SAME shift (matching how Pine pushes the
// label and the features together each bar). Compare entries against the live
// TradingView indicator on a demo account before trusting the direction here.
double GetLabel(int shift)
{
   double atShift     = iClose(NULL, 0, shift);
   double fourBarsBack = iClose(NULL, 0, shift + 4);
   if (fourBarsBack < atShift) return -1.0;
   if (fourBarsBack > atShift) return 1.0;
   return 0.0;
}

// VALIDATE THIS #2: the Pine source's exact search-window bounds
// (`maxBarsBackIndex`/`sizeLoop`, derived from `last_bar_index`) are a
// documented source of confusion even among Pine developers. This port uses
// the standard, widely-adopted interpretation: a sliding window over the most
// recent MaxBarsBack processed bars, oldest-to-newest, with the same
// modulo-4 index-parity spacing and ratcheting lastDistance selection as the
// original. Confirm this produces the same entries as the TradingView
// indicator before trusting it live.
double RunKnn()
{
   int oldestShift = IncludeFullHistory ? g_historyLen : MathMin(g_historyLen, MaxBarsBack);
   if (oldestShift < 10) return 0.0; // not enough warm history yet

   double cf1, cf2, cf3, cf4, cf5;
   GetFeatures(1, cf1, cf2, cf3, cf4, cf5);

   int capacity = NeighborsCount + 1;
   double distBuf[]; ArrayResize(distBuf, capacity);
   double predBuf[]; ArrayResize(predBuf, capacity);
   int count = 0;
   double lastDistance = -1.0;
   int N = oldestShift;

   for (int s = oldestShift; s >= 1; s--)
   {
      int iIndex = N - s; // 0-based chronological push-index, mirrors Pine's array index
      if (iIndex % 4 == 0)
         continue;

      double f1, f2, f3, f4, f5;
      GetFeatures(s, f1, f2, f3, f4, f5);
      double dist = MathLog(1.0 + MathAbs(cf1 - f1))
                  + MathLog(1.0 + MathAbs(cf2 - f2))
                  + MathLog(1.0 + MathAbs(cf3 - f3))
                  + MathLog(1.0 + MathAbs(cf4 - f4))
                  + MathLog(1.0 + MathAbs(cf5 - f5));

      if (dist < lastDistance)
         continue;

      lastDistance = dist;
      if (count < capacity)
      {
         distBuf[count] = dist;
         predBuf[count] = GetLabel(s);
         count++;
      }

      if (count > NeighborsCount)
      {
         int cutIdx = (int)MathRound(NeighborsCount * 3.0 / 4.0);
         if (cutIdx < 0) cutIdx = 0;
         if (cutIdx >= count) cutIdx = count - 1;
         lastDistance = distBuf[cutIdx];
         for (int k = 0; k < count - 1; k++) { distBuf[k] = distBuf[k + 1]; predBuf[k] = predBuf[k + 1]; }
         count--;
      }
   }

   double sum = 0;
   for (int k = 0; k < count; k++) sum += predBuf[k];
   return sum;
}

// ================================
// ==== Kernel regression (Nadaraya-Watson) - entry filter only ========
// ================================
double KernelRQ(int offset)
{
   double currentWeight = 0, cumulativeWeight = 0;
   for (int i = 0; i <= KernelRegressionLevel; i++)
   {
      double y = iClose(NULL, 0, offset + 1 + i);
      double w = MathPow(1 + (MathPow(i, 2) / (MathPow(KernelLookback, 2) * 2 * KernelRelWeight)), -KernelRelWeight);
      currentWeight += y * w;
      cumulativeWeight += w;
   }
   return (cumulativeWeight != 0) ? currentWeight / cumulativeWeight : 0.0;
}

double KernelGaussian(int lookback, int offset)
{
   double currentWeight = 0, cumulativeWeight = 0;
   for (int i = 0; i <= KernelRegressionLevel; i++)
   {
      double y = iClose(NULL, 0, offset + 1 + i);
      double w = MathExp(-(MathPow(i, 2)) / (2 * MathPow(lookback, 2)));
      currentWeight += y * w;
      cumulativeWeight += w;
   }
   return (cumulativeWeight != 0) ? currentWeight / cumulativeWeight : 0.0;
}

bool GetKernelDirection(bool &bullish, bool &bearish)
{
   if (!UseKernelFilter) { bullish = true; bearish = true; return true; }

   double yhat1Now   = KernelRQ(0);
   double yhat1Prev1  = KernelRQ(1);
   double yhat1Prev2  = KernelRQ(2);

   if (UseKernelSmoothing)
   {
      double yhat2Now   = KernelGaussian(KernelLookback - KernelLag, 0);
      double yhat2Prev1 = KernelGaussian(KernelLookback - KernelLag, 1);
      bool crossUp   = (yhat2Prev1 <= yhat1Prev1) && (yhat2Now > yhat1Now);
      bool crossDown = (yhat2Prev1 >= yhat1Prev1) && (yhat2Now < yhat1Now);
      bullish = (yhat2Now >= yhat1Now);
      bearish = (yhat2Now <= yhat1Now);
      return true;
   }

   bool isBullishRate = yhat1Prev1 < yhat1Now;
   bool isBearishRate = yhat1Prev1 > yhat1Now;
   bullish = isBullishRate;
   bearish = isBearishRate;
   return true;
}

// ================================
// ==== Per-bar signal evaluation + entry ========
// ================================
void ProcessConfirmedBar(int shift, bool allowTrade)
{
   double prediction = RunKnn();

   bool volOk = UseVolatilityFilter ? (iATR(NULL, 0, 1, 1) > iATR(NULL, 0, 10, 1)) : true;
   bool regimeOk = (g_historyLen >= 1) ? g_regimePass[1] : true;
   bool adxOk = UseAdxFilter ? (iADX(NULL, 0, 14, PRICE_CLOSE, MODE_MAIN, 1) > AdxFilterThreshold) : true;
   bool filterAll = volOk && regimeOk && adxOk;

   int newSignal = g_sigHist[0]; // sticky by default, matches Pine's nz(signal[1])
   if (prediction > 0 && filterAll) newSignal = 1;
   else if (prediction < 0 && filterAll) newSignal = -1;

   bool signalChanged = (newSignal != g_sigHist[0]);
   if (signalChanged) g_barsHeld = 0; else g_barsHeld++;

   bool isEmaUp   = UseEmaFilter ? (iClose(NULL, 0, 1) > iMA(NULL, 0, EmaPeriod, 0, MODE_EMA, PRICE_CLOSE, 1)) : true;
   bool isEmaDown = UseEmaFilter ? (iClose(NULL, 0, 1) < iMA(NULL, 0, EmaPeriod, 0, MODE_EMA, PRICE_CLOSE, 1)) : true;
   bool isSmaUp   = UseSmaFilter ? (iClose(NULL, 0, 1) > iMA(NULL, 0, SmaPeriod, 0, MODE_SMA, PRICE_CLOSE, 1)) : true;
   bool isSmaDown = UseSmaFilter ? (iClose(NULL, 0, 1) < iMA(NULL, 0, SmaPeriod, 0, MODE_SMA, PRICE_CLOSE, 1)) : true;

   bool isBuySignal  = (newSignal == 1)  && isEmaUp && isSmaUp;
   bool isSellSignal = (newSignal == -1) && isEmaDown && isSmaDown;
   bool isNewBuySignal  = isBuySignal && signalChanged;
   bool isNewSellSignal = isSellSignal && signalChanged;

   bool kernelBullish, kernelBearish;
   GetKernelDirection(kernelBullish, kernelBearish);

   bool startLong  = isNewBuySignal  && kernelBullish && isEmaUp && isSmaUp;
   bool startShort = isNewSellSignal && kernelBearish && isEmaDown && isSmaDown;

   // shift signal history: [0]=signal[1] becomes signal[2], etc.
   g_sigHist[3] = g_sigHist[2];
   g_sigHist[2] = g_sigHist[1];
   g_sigHist[1] = g_sigHist[0];
   g_sigHist[0] = newSignal;

   if (DebugLog)
      Print("LDC EA debug: shift=", shift, " prediction=", prediction, " signal=", newSignal,
            " barsHeld=", g_barsHeld, " startLong=", startLong, " startShort=", startShort);

   if (!allowTrade)
      return; // historical replay - state only, never place a real trade

   if (startLong)  PlaceTrade("buy");
   if (startShort) PlaceTrade("sell");
}

// ================================
// ==== Order management (same pattern as PB_EMA_MT4_EA_Trailing.mq4) ====
// ================================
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
   if (PositionOpenForThisEA())
   {
      Print("LDC EA: skip ", side, " signal - a position is already open for magic ", MagicNumber);
      return;
   }

   double lots = CalculateLotSize();
   if (lots <= 0)
   {
      Print("LDC EA: skip ", side, " signal - computed lot size is 0");
      return;
   }

   int    orderType;
   double price, sl, tp;
   if (side == "buy")
   {
      orderType = OP_BUY;
      price = Ask;
      sl = price - StopLossPips * PipSize;
      tp = price + TakeProfitPips * PipSize;
   }
   else
   {
      orderType = OP_SELL;
      price = Bid;
      sl = price + StopLossPips * PipSize;
      tp = price - TakeProfitPips * PipSize;
   }

   ResetLastError();
   int ticket = OrderSend(Symbol(), orderType, lots, price, Slippage, sl, tp,
                          "ldc-ml", MagicNumber, 0, side == "buy" ? clrLime : clrRed);
   if (ticket < 0)
      Print("LDC EA: OrderSend failed, error ", GetLastError(), " side=", side, " lots=", lots, " price=", price);
   else
      Print("LDC EA: opened ", side, " ticket=", ticket, " lots=", lots, " price=", price, " sl=", sl, " tp=", tp);
}

// Moves SL to entry +/- BreakEvenOffsetPips once price has moved BreakEvenTriggerPips
// in favor; when UseTrailingStop is enabled the stop then keeps tightening behind the
// current price (floored at the break-even offset) instead of freezing in place.
void ManageBreakEven()
{
   if (BreakEvenTriggerPips <= 0)
      return;

   double triggerDist = BreakEvenTriggerPips * PipSize;
   double offsetDist  = BreakEvenOffsetPips * PipSize;
   double trailDist   = TrailingStopPips * PipSize;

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

      double desiredSl;
      if (UseTrailingStop)
      {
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
         Print("LDC EA: break-even/trailing OrderModify failed, error ", GetLastError(), " ticket=", OrderTicket());
      else
         Print("LDC EA: break-even/trailing applied ticket=", OrderTicket(), " new_sl=", desiredSl);
   }
}
