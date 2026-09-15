//+------------------------------------------------------------------+
//|                                       SpecV2Ema200Retest.mq5      |
//|                                                                    |
//| MT5 Expert Advisor port of the TradingView "PlayBit EMA Frizz      |
//| Continuation" Pine Script, "200 Channel Retest (Spec v2)" signal   |
//| mode, wired to match the entry/position-management config used    |
//| by trading_bot (mt5_execution.py / config.py / .env).              |
//|                                                                    |
//| Signal logic (mirrors Pine spec v2):                              |
//|   - 200 EMA High/Close channel (top = max(EMA(high,200),          |
//|     EMA(close,200)), bottom = min of the two).                    |
//|   - Bias arming: a channel-exit flip (BELOW->ABOVE or ABOVE->      |
//|     BELOW) arms a PENDING retest in that direction.                |
//|   - Breakout confirmation: price must travel InpMinConfirmPips      |
//|     beyond the band before the retest becomes fully armed.         |
//|   - First touch back into the band after confirmation fires the    |
//|     entry (or requires a close back inside if EntryOnTouch=false). |
//|   - Optional retest expiry after N bars.                           |
//|                                                                    |
//| Trade management (mirrors .env / trading_bot mt5_execution.py):    |
//|   - Fixed pip SL/TP, spread filter, trade cooldown.                |
//|   - Position sizing priority: fixed lot > lot-per-1000-balance >   |
//|     risk % > broker minimum lot.                                  |
//|   - Break-even stop move, optional ATR trailing stop.              |
//|   - Daily risk breaker: max daily loss, max drawdown, max          |
//|     consecutive losses, max trades/day.                           |
//+------------------------------------------------------------------+
#property copyright "Midas Fate"
#property version   "1.00"
#property strict

#include <Trade\Trade.mqh>

CTrade trade;

//--- Signal: 200 EMA Channel Retest (Spec v2)
input group "=== Signal: 200 EMA Channel Retest (Spec v2) ==="
input int    InpAnchorEmaLen        = 200;    // Anchor EMA Length (High/Close channel)
input double InpMinConfirmPips      = 65.0;   // Min breakout confirmation distance (pips)
input bool   InpEntryOnTouch        = true;   // Enter on touch vs require close back inside band
input int    InpRetestExpiryBars    = 0;      // Bars until an armed retest expires (0 = off)

//--- Risk & trade management
input group "=== Risk & Trade Management ==="
input double InpPipSize             = 0.10;   // PIP_SIZE
input double InpSlPips              = 70.0;   // MT5_SL_PIPS
input double InpTpPips               = 70.0;  // MT5_TP_PIPS
input double InpMaxSpreadPips       = 20.0;   // MAX_SPREAD_PIPS
input double InpCooldownMinutes     = 30.0;   // TV_TRADE_COOLDOWN_MINUTES / Pine alertCooldownMinutes
input int    InpSlippagePoints      = 30;     // MT5_SLIPPAGE
input bool   InpAllowMultiplePositions = false; // MT5_ALLOW_MULTIPLE_POSITIONS
input long   InpMagicNumber         = 20260629; // MT5_BASE_MAGIC

//--- Position sizing (priority mirrors run_mt5_trade in mt5_execution.py)
input group "=== Position Sizing ==="
input double InpFixedLot            = 0.0;    // MT5_FIXED_LOT (0 = disabled)
input double InpLotPer1000Balance   = 0.02;   // MT5_LOT_PER_1000_BALANCE (0 = disabled)
input bool   InpUseRiskPct          = true;   // MT5_USE_RISK_PCT (only used if the two above are disabled)
input double InpRiskPct             = 1.0;    // MT5_RISK_PCT

//--- Break-even
input group "=== Break-Even ==="
input bool   InpBreakEvenEnabled       = true;   // MT5_BREAK_EVEN_ENABLED
input double InpBreakEvenTriggerPips   = 35.0;   // MT5_BREAK_EVEN_TRIGGER_PIPS
input double InpBreakEvenOffsetPips    = 3.0;    // MT5_BREAK_EVEN_OFFSET_PIPS (clamped 0-5 as in the bot)

//--- ATR trailing stop (disabled by default per .env)
input group "=== ATR Trailing Stop ==="
input bool   InpTrailingStopEnabled = false;  // MT5_TRAILING_STOP_ENABLED
input double InpTrailActivateR      = 1.2;    // MT5_TRAIL_ACTIVATE_R
input int    InpTrailAtrPeriod      = 14;     // MT5_TRAIL_ATR_PERIOD
input double InpTrailAtrMult        = 1.4;    // MT5_TRAIL_ATR_MULT
input double InpTrailMinStepAtr     = 0.35;   // MT5_TRAIL_MIN_STEP_ATR

//--- Daily risk breaker
input group "=== Daily Risk Limits ==="
input double InpMaxDailyLossUsd      = 50.0;  // MAX_DAILY_LOSS_USDT
input double InpMaxDrawdownPct       = 5.0;   // MAX_DRAWDOWN_PCT
input int    InpMaxConsecutiveLosses = 3;     // MAX_CONSECUTIVE_LOSSES
input int    InpMaxTradesPerDay      = 6;     // MAX_TRADES_PER_DAY

//--- Signal state machine
enum ChannelState { STATE_IN_CHANNEL, STATE_ABOVE, STATE_BELOW };
enum ArmedState   { ARMED_NONE, ARMED_PENDING_BULL, ARMED_PENDING_BEAR, ARMED_BULL, ARMED_BEAR };

ChannelState g_lastOuterState = STATE_IN_CHANNEL;
ArmedState   g_armedRetest    = ARMED_NONE;
int          g_barsSinceArm   = 0;
double       g_specTop        = 0.0;
double       g_specBot        = 0.0;
datetime     g_lastAlertTime  = 0;
datetime     g_lastBarTime    = 0;

int g_emaHighHandle  = INVALID_HANDLE;
int g_emaCloseHandle = INVALID_HANDLE;
int g_atrHandle      = INVALID_HANDLE;

//--- daily risk breaker state
datetime g_dayStart          = 0;
double   g_peakEquity        = 0.0;
double   g_realizedPnlToday  = 0.0;
int      g_tradesToday       = 0;
int      g_consecutiveLosses = 0;
bool     g_breakerTripped    = false;

//--- open-position tracking (break-even / trailing)
ulong  g_beTicket           = 0;
bool   g_beMoved            = false;
double g_initialSlDistance  = 0.0;

//+------------------------------------------------------------------+
//| Daily counters reset at UTC day rollover                          |
//+------------------------------------------------------------------+
void ResetDailyStateIfNeeded()
{
   MqlDateTime dt;
   TimeToStruct(TimeCurrent(), dt);
   dt.hour = 0; dt.min = 0; dt.sec = 0;
   datetime today = StructToTime(dt);

   double equity = AccountInfoDouble(ACCOUNT_EQUITY);

   if(g_dayStart != today)
   {
      g_dayStart          = today;
      g_realizedPnlToday  = 0.0;
      g_tradesToday       = 0;
      g_consecutiveLosses = 0;
   }
   g_peakEquity = MathMax(g_peakEquity, equity);
}

//+------------------------------------------------------------------+
//| Evaluate daily loss / drawdown / streak / trade-count breakers    |
//+------------------------------------------------------------------+
void UpdateDailyBreaker()
{
   double equity  = AccountInfoDouble(ACCOUNT_EQUITY);
   bool   tripped = false;
   string reason  = "";

   if(InpMaxDailyLossUsd > 0 && g_realizedPnlToday <= -InpMaxDailyLossUsd)
   {
      tripped = true;
      reason  = StringFormat("daily loss limit reached (%.2f <= -%.2f)", g_realizedPnlToday, InpMaxDailyLossUsd);
   }
   else if(InpMaxDrawdownPct > 0 && g_peakEquity > 0)
   {
      double dd = ((g_peakEquity - equity) / g_peakEquity) * 100.0;
      if(dd >= InpMaxDrawdownPct)
      {
         tripped = true;
         reason  = StringFormat("max drawdown reached (%.2f%% >= %.2f%%)", dd, InpMaxDrawdownPct);
      }
   }
   else if(InpMaxConsecutiveLosses > 0 && g_consecutiveLosses >= InpMaxConsecutiveLosses)
   {
      tripped = true;
      reason  = StringFormat("max consecutive losses reached (%d >= %d)", g_consecutiveLosses, InpMaxConsecutiveLosses);
   }
   else if(InpMaxTradesPerDay > 0 && g_tradesToday >= InpMaxTradesPerDay)
   {
      tripped = true;
      reason  = StringFormat("max trades per day reached (%d >= %d)", g_tradesToday, InpMaxTradesPerDay);
   }

   if(tripped && !g_breakerTripped)
      PrintFormat("Risk breaker activated: %s", reason);
   else if(!tripped && g_breakerTripped)
      Print("Risk breaker cleared. Trading can resume.");

   g_breakerTripped = tripped;
}

//+------------------------------------------------------------------+
//| True once per newly closed bar                                    |
//+------------------------------------------------------------------+
bool IsNewBar()
{
   datetime t = iTime(_Symbol, PERIOD_CURRENT, 0);
   if(t != g_lastBarTime)
   {
      g_lastBarTime = t;
      return true;
   }
   return false;
}

//+------------------------------------------------------------------+
//| Fetch EMA(high) / EMA(close) values at a given shift               |
//+------------------------------------------------------------------+
bool GetBarEma(int shift, double &emaHigh, double &emaClose)
{
   double bufH[], bufC[];
   if(CopyBuffer(g_emaHighHandle, 0, shift, 1, bufH) <= 0)
      return false;
   if(CopyBuffer(g_emaCloseHandle, 0, shift, 1, bufC) <= 0)
      return false;
   emaHigh  = bufH[0];
   emaClose = bufC[0];
   return true;
}

//+------------------------------------------------------------------+
//| Update channel/arming state using the just-closed bar (shift 1)   |
//+------------------------------------------------------------------+
void UpdateSignalStateOnBarClose()
{
   if(Bars(_Symbol, PERIOD_CURRENT) < InpAnchorEmaLen)
      return;

   double emaHigh, emaClose;
   if(!GetBarEma(1, emaHigh, emaClose))
      return;

   double close1 = iClose(_Symbol, PERIOD_CURRENT, 1);
   double high1  = iHigh(_Symbol, PERIOD_CURRENT, 1);
   double low1   = iLow(_Symbol, PERIOD_CURRENT, 1);

   g_specTop = MathMax(emaHigh, emaClose);
   g_specBot = MathMin(emaHigh, emaClose);

   ChannelState state;
   if(close1 > g_specTop)
      state = STATE_ABOVE;
   else if(close1 < g_specBot)
      state = STATE_BELOW;
   else
      state = STATE_IN_CHANNEL;

   // Arm the first retest only on a genuine flip between the two outer regimes.
   if(state != STATE_IN_CHANNEL && state != g_lastOuterState)
   {
      if(g_lastOuterState == STATE_BELOW && state == STATE_ABOVE)
      {
         g_armedRetest  = ARMED_PENDING_BULL;
         g_barsSinceArm = 0;
      }
      else if(g_lastOuterState == STATE_ABOVE && state == STATE_BELOW)
      {
         g_armedRetest  = ARMED_PENDING_BEAR;
         g_barsSinceArm = 0;
      }
      g_lastOuterState = state;
   }

   double confirmDist = InpMinConfirmPips * InpPipSize;

   if(g_armedRetest == ARMED_PENDING_BULL)
   {
      if(g_barsSinceArm >= 1 && high1 >= g_specTop + confirmDist)
         g_armedRetest = ARMED_BULL;
      g_barsSinceArm++;
   }
   else if(g_armedRetest == ARMED_PENDING_BEAR)
   {
      if(g_barsSinceArm >= 1 && low1 <= g_specBot - confirmDist)
         g_armedRetest = ARMED_BEAR;
      g_barsSinceArm++;
   }
   else if(g_armedRetest != ARMED_NONE)
   {
      g_barsSinceArm++;
   }

   if(InpRetestExpiryBars > 0 && g_armedRetest != ARMED_NONE && g_barsSinceArm > InpRetestExpiryBars)
   {
      g_armedRetest  = ARMED_NONE;
      g_barsSinceArm = 0;
   }
}

//+------------------------------------------------------------------+
//| Any open position for this symbol/magic?                          |
//+------------------------------------------------------------------+
bool HasOpenPosition()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      if((long)PositionGetInteger(POSITION_MAGIC) != InpMagicNumber)
         continue;
      return true;
   }
   return false;
}

//+------------------------------------------------------------------+
//| Current spread expressed in pips                                  |
//+------------------------------------------------------------------+
double GetSpreadPips()
{
   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   if(bid <= 0 || ask <= 0 || InpPipSize <= 0)
      return 0.0;
   return (ask - bid) / InpPipSize;
}

//+------------------------------------------------------------------+
//| Round volume to the symbol's step/min/max                         |
//+------------------------------------------------------------------+
double NormalizeVolume(double volume)
{
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double minVol = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double maxVol = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   if(step <= 0)
      step = 0.01;

   double steps      = MathFloor(volume / step + 1e-8);
   double normalized  = steps * step;
   normalized = MathMax(minVol, MathMin(normalized, maxVol));

   int decimals = 2;
   if(step >= 1.0)
      decimals = 0;
   else if(step >= 0.1)
      decimals = 1;

   return NormalizeDouble(normalized, decimals);
}

//+------------------------------------------------------------------+
//| Volume from risk amount using the symbol's tick value/size         |
//+------------------------------------------------------------------+
double VolumeFromRisk(double riskAmount, double slDistance)
{
   if(riskAmount <= 0 || slDistance <= 0)
      return 0.0;

   double tickSize  = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   double tickValue = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   if(tickSize <= 0 || tickValue <= 0)
      return 0.0;

   double lossPerLot = (slDistance / tickSize) * tickValue;
   if(lossPerLot <= 0)
      return 0.0;

   return riskAmount / lossPerLot;
}

//+------------------------------------------------------------------+
//| Lot sizing priority: fixed lot > lot-per-1000-balance > risk %     |
//+------------------------------------------------------------------+
double CalculateVolume(double slDistance)
{
   double volume;
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);

   if(InpFixedLot > 0)
   {
      volume = InpFixedLot;
   }
   else if(InpLotPer1000Balance > 0)
   {
      // InpLotPer1000Balance also acts as the floor lot size for balances under 1000.
      volume = MathMax(InpLotPer1000Balance, InpLotPer1000Balance * (balance / 1000.0));
   }
   else if(InpUseRiskPct && slDistance > 0)
   {
      double riskAmount = balance * (InpRiskPct / 100.0);
      volume = VolumeFromRisk(riskAmount, slDistance);
   }
   else
   {
      volume = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   }

   return NormalizeVolume(volume);
}

//+------------------------------------------------------------------+
//| Send the market order for a confirmed signal                      |
//+------------------------------------------------------------------+
void OpenPosition(ENUM_ORDER_TYPE orderType)
{
   double price = (orderType == ORDER_TYPE_BUY) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(price <= 0)
   {
      Print("Entry price unavailable; skipping entry");
      return;
   }

   double slDist = InpSlPips * InpPipSize;
   double tpDist = InpTpPips * InpPipSize;
   double sl = (orderType == ORDER_TYPE_BUY) ? price - slDist : price + slDist;
   double tp = (orderType == ORDER_TYPE_BUY) ? price + tpDist : price - tpDist;

   double volume = CalculateVolume(slDist);
   if(volume <= 0)
   {
      Print("Calculated volume is zero; skipping entry");
      return;
   }

   sl = NormalizeDouble(sl, _Digits);
   tp = NormalizeDouble(tp, _Digits);

   bool ok = (orderType == ORDER_TYPE_BUY)
      ? trade.Buy(volume, _Symbol, price, sl, tp, "spec-ema-channel")
      : trade.Sell(volume, _Symbol, price, sl, tp, "spec-ema-channel");

   if(ok)
   {
      g_tradesToday++;
      g_beMoved = false;
      g_beTicket = 0;
      g_initialSlDistance = slDist;
      PrintFormat("Order placed: %s volume=%.2f price=%.5f sl=%.5f tp=%.5f", EnumToString(orderType), volume, price, sl, tp);
   }
   else
   {
      PrintFormat("Order failed: retcode=%d comment=%s", trade.ResultRetcode(), trade.ResultRetcodeDescription());
   }
}

//+------------------------------------------------------------------+
//| Check retest touch on the just-closed bar and fire an entry        |
//+------------------------------------------------------------------+
void TryEnterOnBarClose()
{
   if(g_armedRetest != ARMED_BULL && g_armedRetest != ARMED_BEAR)
      return;

   double high1  = iHigh(_Symbol, PERIOD_CURRENT, 1);
   double low1   = iLow(_Symbol, PERIOD_CURRENT, 1);
   double close1 = iClose(_Symbol, PERIOD_CURRENT, 1);

   bool longSignal = false, shortSignal = false;

   if(g_armedRetest == ARMED_BULL)
   {
      bool touched = (low1 <= g_specTop);
      bool valid   = InpEntryOnTouch ? touched : (touched && close1 >= g_specTop);
      if(valid)
      {
         longSignal    = true;
         g_armedRetest = ARMED_NONE;
         g_barsSinceArm = 0;
      }
   }
   else // ARMED_BEAR
   {
      bool touched = (high1 >= g_specBot);
      bool valid   = InpEntryOnTouch ? touched : (touched && close1 <= g_specBot);
      if(valid)
      {
         shortSignal   = true;
         g_armedRetest = ARMED_NONE;
         g_barsSinceArm = 0;
      }
   }

   if(!longSignal && !shortSignal)
      return;

   // Cooldown mirrors Pine's alertCooldownMinutes / TV_TRADE_COOLDOWN_MINUTES.
   if(InpCooldownMinutes > 0 && g_lastAlertTime > 0)
   {
      double minutesSince = (double)(TimeCurrent() - g_lastAlertTime) / 60.0;
      if(minutesSince < InpCooldownMinutes)
      {
         PrintFormat("Signal suppressed by cooldown (%.1f/%.1f minutes elapsed)", minutesSince, InpCooldownMinutes);
         return;
      }
   }
   g_lastAlertTime = TimeCurrent();

   if(g_breakerTripped)
   {
      Print("Signal skipped: daily risk breaker tripped");
      return;
   }

   if(!InpAllowMultiplePositions && HasOpenPosition())
   {
      Print("Signal skipped: position already open and multiple positions disabled");
      return;
   }

   double spreadPips = GetSpreadPips();
   if(InpMaxSpreadPips > 0 && spreadPips > InpMaxSpreadPips)
   {
      PrintFormat("Signal skipped: spread too wide (%.1f > %.1f pips)", spreadPips, InpMaxSpreadPips);
      return;
   }

   OpenPosition(longSignal ? ORDER_TYPE_BUY : ORDER_TYPE_SELL);
}

//+------------------------------------------------------------------+
//| Select our managed position (if any) for the current tick         |
//+------------------------------------------------------------------+
bool SelectManagedPosition()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      if((long)PositionGetInteger(POSITION_MAGIC) != InpMagicNumber)
         continue;
      return true; // position stays selected for subsequent PositionGet*() calls
   }
   return false;
}

//+------------------------------------------------------------------+
//| Move SL to break-even + offset once the trigger distance is hit   |
//+------------------------------------------------------------------+
void ApplyBreakEven()
{
   if(InpBreakEvenTriggerPips <= 0 || InpPipSize <= 0)
      return;

   ulong ticket = PositionGetInteger(POSITION_TICKET);
   if(ticket != g_beTicket)
   {
      g_beTicket = ticket;
      g_beMoved  = false;
   }
   if(g_beMoved)
      return;

   long   type      = PositionGetInteger(POSITION_TYPE);
   double entry     = PositionGetDouble(POSITION_PRICE_OPEN);
   double currentSl = PositionGetDouble(POSITION_SL);
   double currentTp = PositionGetDouble(POSITION_TP);

   double mark = (type == POSITION_TYPE_BUY) ? SymbolInfoDouble(_Symbol, SYMBOL_BID) : SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   if(mark <= 0)
      return;

   double favorable    = (type == POSITION_TYPE_BUY) ? (mark - entry) : (entry - mark);
   double triggerDist  = InpBreakEvenTriggerPips * InpPipSize;
   if(favorable < triggerDist)
      return;

   // Bot clamps the offset to [0, 5] pips regardless of the configured value.
   double offsetPips = MathMin(5.0, MathMax(0.0, InpBreakEvenOffsetPips));
   double offsetDist = offsetPips * InpPipSize;
   double desiredSl   = (type == POSITION_TYPE_BUY) ? entry + offsetDist : entry - offsetDist;

   bool moreProtective = (type == POSITION_TYPE_BUY)
      ? (currentSl <= 0 || desiredSl > currentSl)
      : (currentSl <= 0 || desiredSl < currentSl);
   if(!moreProtective)
      return;

   bool validStop = (type == POSITION_TYPE_BUY) ? (desiredSl < mark) : (desiredSl > mark);
   if(!validStop)
      return;

   long   stopsLevel  = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL);
   double point        = SymbolInfoDouble(_Symbol, SYMBOL_POINT);
   double minStopDist  = stopsLevel * point;
   bool   distOk = (type == POSITION_TYPE_BUY) ? (desiredSl <= mark - minStopDist) : (desiredSl >= mark + minStopDist);
   if(minStopDist > 0 && !distOk)
      return;

   desiredSl = NormalizeDouble(desiredSl, _Digits);
   if(trade.PositionModify(ticket, desiredSl, currentTp))
   {
      g_beMoved = true;
      PrintFormat("Break-even applied: side=%s entry=%.5f new_sl=%.5f", (type == POSITION_TYPE_BUY ? "BUY" : "SELL"), entry, desiredSl);
   }
}

//+------------------------------------------------------------------+
//| Optional ATR-based trailing stop (disabled by default)            |
//+------------------------------------------------------------------+
void ApplyTrailingStop()
{
   if(g_atrHandle == INVALID_HANDLE || g_initialSlDistance <= 0)
      return;

   ulong  ticket    = PositionGetInteger(POSITION_TICKET);
   long   type      = PositionGetInteger(POSITION_TYPE);
   double entry     = PositionGetDouble(POSITION_PRICE_OPEN);
   double currentSl = PositionGetDouble(POSITION_SL);
   double currentTp = PositionGetDouble(POSITION_TP);
   if(currentSl <= 0)
      return;

   double mark = (type == POSITION_TYPE_BUY) ? SymbolInfoDouble(_Symbol, SYMBOL_BID) : SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   if(mark <= 0)
      return;

   double favorable = (type == POSITION_TYPE_BUY) ? (mark - entry) : (entry - mark);
   if(favorable < InpTrailActivateR * g_initialSlDistance)
      return;

   double atrBuf[];
   if(CopyBuffer(g_atrHandle, 0, 1, 1, atrBuf) <= 0)
      return;
   double atrValue = atrBuf[0];
   if(atrValue <= 0)
      return;

   double trailOffset = atrValue * InpTrailAtrMult;
   if(trailOffset <= 0)
      return;
   double minStep = MathMax(0.0, atrValue * InpTrailMinStepAtr);

   long   stopsLevel = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL);
   double point       = SymbolInfoDouble(_Symbol, SYMBOL_POINT);
   double minStopDist = stopsLevel * point;

   double newSl;
   if(type == POSITION_TYPE_BUY)
   {
      double candidate = mark - trailOffset;
      newSl = MathMax(candidate, entry); // never trail below break-even once activated
      if(newSl <= currentSl || newSl >= mark)
         return;
      if(minStopDist > 0 && newSl > mark - minStopDist)
         return;
      if(minStep > 0 && (newSl - currentSl) < minStep)
         return;
   }
   else
   {
      double candidate = mark + trailOffset;
      newSl = MathMin(candidate, entry); // never trail above break-even once activated
      if(newSl >= currentSl || newSl <= mark)
         return;
      if(minStopDist > 0 && newSl < mark + minStopDist)
         return;
      if(minStep > 0 && (currentSl - newSl) < minStep)
         return;
   }

   newSl = NormalizeDouble(newSl, _Digits);
   if(trade.PositionModify(ticket, newSl, currentTp))
      PrintFormat("Trailing stop updated: side=%s new_sl=%.5f", (type == POSITION_TYPE_BUY ? "BUY" : "SELL"), newSl);
}

//+------------------------------------------------------------------+
//| Manage any open position: break-even then trailing stop            |
//+------------------------------------------------------------------+
void ManageOpenPosition()
{
   if(!SelectManagedPosition())
   {
      g_beMoved = false;
      g_beTicket = 0;
      g_initialSlDistance = 0.0;
      return;
   }

   if(InpBreakEvenEnabled)
      ApplyBreakEven();

   if(InpTrailingStopEnabled)
      ApplyTrailingStop();
}

//+------------------------------------------------------------------+
//| Expert initialization                                             |
//+------------------------------------------------------------------+
int OnInit()
{
   g_emaHighHandle  = iMA(_Symbol, PERIOD_CURRENT, InpAnchorEmaLen, 0, MODE_EMA, PRICE_HIGH);
   g_emaCloseHandle = iMA(_Symbol, PERIOD_CURRENT, InpAnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE);
   if(g_emaHighHandle == INVALID_HANDLE || g_emaCloseHandle == INVALID_HANDLE)
   {
      Print("Failed to create EMA indicator handles");
      return(INIT_FAILED);
   }

   if(InpTrailingStopEnabled)
   {
      g_atrHandle = iATR(_Symbol, PERIOD_CURRENT, InpTrailAtrPeriod);
      if(g_atrHandle == INVALID_HANDLE)
      {
         Print("Failed to create ATR indicator handle");
         return(INIT_FAILED);
      }
   }

   trade.SetExpertMagicNumber((ulong)InpMagicNumber);
   trade.SetDeviationInPoints(InpSlippagePoints);

   ResetDailyStateIfNeeded();
   return(INIT_SUCCEEDED);
}

//+------------------------------------------------------------------+
//| Expert deinitialization                                           |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
{
   if(g_emaHighHandle != INVALID_HANDLE)
      IndicatorRelease(g_emaHighHandle);
   if(g_emaCloseHandle != INVALID_HANDLE)
      IndicatorRelease(g_emaCloseHandle);
   if(g_atrHandle != INVALID_HANDLE)
      IndicatorRelease(g_atrHandle);
}

//+------------------------------------------------------------------+
//| Expert tick handler                                                |
//+------------------------------------------------------------------+
void OnTick()
{
   ResetDailyStateIfNeeded();
   UpdateDailyBreaker();

   ManageOpenPosition();

   if(!IsNewBar())
      return;

   UpdateSignalStateOnBarClose();
   TryEnterOnBarClose();
}

//+------------------------------------------------------------------+
//| Track realized P&L / loss streak from closed deals for the        |
//| daily risk breaker                                                 |
//+------------------------------------------------------------------+
void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request, const MqlTradeResult &result)
{
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD)
      return;

   ulong dealTicket = trans.deal;
   if(!HistoryDealSelect(dealTicket))
      return;

   if((long)HistoryDealGetInteger(dealTicket, DEAL_MAGIC) != InpMagicNumber)
      return;
   if(HistoryDealGetString(dealTicket, DEAL_SYMBOL) != _Symbol)
      return;

   long entryType = HistoryDealGetInteger(dealTicket, DEAL_ENTRY);
   if(entryType != DEAL_ENTRY_OUT && entryType != DEAL_ENTRY_OUT_BY)
      return;

   double profit = HistoryDealGetDouble(dealTicket, DEAL_PROFIT)
                  + HistoryDealGetDouble(dealTicket, DEAL_SWAP)
                  + HistoryDealGetDouble(dealTicket, DEAL_COMMISSION);

   g_realizedPnlToday += profit;
   if(profit < 0)
      g_consecutiveLosses++;
   else if(profit > 0)
      g_consecutiveLosses = 0;
}
//+------------------------------------------------------------------+
