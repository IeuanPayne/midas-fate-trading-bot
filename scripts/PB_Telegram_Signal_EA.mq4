#property strict
#property description "Watches Telegram-sourced XAUUSD zone signals (dropped as files by trading_bot/telegram_signal_bridge.py) and places/manages the trades directly - no Python execution involved."

input string SignalFolderName          = "TelegramSignals"; // subfolder under the terminal's COMMON Files folder; must match TELEGRAM_SIGNAL_FILE_DIR's last path segment
input string StateFileName             = "telegram_signal_ea_state.txt"; // persists active zone watches/positions across EA restarts
input string TargetSymbol              = ""; // "" = use the chart's own symbol; set explicitly to restrict to one symbol regardless of chart
input int    PollIntervalSeconds       = 5;  // how often the pending signal folder is scanned
input int    MagicNumber               = 20260922;
input double LotPer1000Balance         = 0.02;  // lots per 1000 account balance; ignored if FixedLot > 0
input double FixedLot                  = 0.0;   // > 0 overrides balance-based sizing
input int    Slippage                  = 5;
input bool   MoveSLToBreakEvenAfterTP1 = true;
input double BreakEvenOffsetPrice      = 0.05; // absolute price units beyond entry once TP1 is hit (e.g. 0.05 for XAUUSD)
input int    ZoneExpiryHours           = 24;   // drop an unfilled zone watch after this many hours; 0 = never expire

// One entry per Telegram setup: NONE-yet-triggered zone watch, or an open/managed position.
struct ZoneSignal
{
   string   id;
   string   symbol;
   int      direction;   // OP_BUY or OP_SELL
   double   zoneLow;
   double   zoneHigh;
   double   sl;
   double   tp1;
   double   tp2;
   double   tp3;          // 0 = not provided by the Telegram message
   datetime created;
   int      ticket;       // 0 until the zone triggers a market order
   double   origLots;
   bool     tp1Done;
   bool     tp2Done;
   bool     cancelled;    // expired or otherwise abandoned before triggering
   bool     complete;     // ticket closed (SL/TP/manual) - nothing left to manage
};

ZoneSignal signals[];

int OnInit()
{
   LoadState();
   ReconcileTickets();
   EventSetTimer(MathMax(1, PollIntervalSeconds));
   Print("Telegram Signal EA: attached to account ", AccountNumber(), " symbol ", EffectiveSymbol(),
         " - ", ArraySize(signals), " signal(s) restored from state");
   return (INIT_SUCCEEDED);
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   SaveState();
}

void OnTimer()
{
   ScanPendingFolder();
   SaveState();
}

void OnTick()
{
   for (int i = 0; i < ArraySize(signals); i++)
   {
      if (signals[i].cancelled || signals[i].complete)
         continue;
      if (signals[i].symbol != EffectiveSymbol())
         continue;

      if (signals[i].ticket == 0)
         TryEnterZone(i);
      else
         ManageOpenSignal(i);
   }
}

string EffectiveSymbol()
{
   return (TargetSymbol == "") ? Symbol() : TargetSymbol;
}

// --- Folder scan / file parsing -------------------------------------------------

void ScanPendingFolder()
{
   string filter = SignalFolderName + "\\pending\\*.txt";
   string fileName;
   long handle = FileFindFirst(filter, fileName, FILE_COMMON);
   if (handle == INVALID_HANDLE)
      return;

   do
   {
      string relPath = SignalFolderName + "\\pending\\" + fileName;
      ZoneSignal parsed;
      if (ParseSignalFile(relPath, parsed) && !SignalKnown(parsed.id))
      {
         parsed.created = TimeCurrent(); // zone-expiry clock starts when the EA ingests it, not when Telegram posted it
         int idx = ArraySize(signals);
         ArrayResize(signals, idx + 1);
         signals[idx] = parsed;
         Print("Telegram Signal EA: ingested new signal ", parsed.id, " ", parsed.symbol, " ",
               (parsed.direction == OP_BUY ? "BUY" : "SELL"), " zone ", parsed.zoneLow, "-", parsed.zoneHigh,
               " sl=", parsed.sl, " tp1=", parsed.tp1, " tp2=", parsed.tp2, " tp3=", parsed.tp3);
      }
      // Consumed either way - malformed/duplicate files are dropped rather than rescanned forever.
      FileDelete(relPath, FILE_COMMON);
   }
   while (FileFindNext(handle, fileName));

   FileFindClose(handle);
}

bool SignalKnown(string id)
{
   for (int i = 0; i < ArraySize(signals); i++)
      if (signals[i].id == id)
         return true;
   return false;
}

bool ParseSignalFile(string relPath, ZoneSignal &out)
{
   int handle = FileOpen(relPath, FILE_READ | FILE_TXT | FILE_COMMON);
   if (handle == INVALID_HANDLE)
      return false;

   out.id = "";
   out.symbol = "";
   out.direction = -1;
   out.zoneLow = 0;
   out.zoneHigh = 0;
   out.sl = 0;
   out.tp1 = 0;
   out.tp2 = 0;
   out.tp3 = 0;
   out.ticket = 0;
   out.origLots = 0;
   out.tp1Done = false;
   out.tp2Done = false;
   out.cancelled = false;
   out.complete = false;

   while (!FileIsEnding(handle))
   {
      string line = FileReadString(handle);
      int eq = StringFind(line, "=");
      if (eq <= 0)
         continue;
      string key   = StringSubstr(line, 0, eq);
      string value = StringSubstr(line, eq + 1);

      if (key == "id")            out.id = value;
      else if (key == "symbol")   out.symbol = value;
      else if (key == "direction")out.direction = (value == "BUY") ? OP_BUY : (value == "SELL" ? OP_SELL : -1);
      else if (key == "zone_low") out.zoneLow = StrToDouble(value);
      else if (key == "zone_high")out.zoneHigh = StrToDouble(value);
      else if (key == "sl")       out.sl = StrToDouble(value);
      else if (key == "tp1")      out.tp1 = StrToDouble(value);
      else if (key == "tp2")      out.tp2 = StrToDouble(value);
      else if (key == "tp3")      out.tp3 = StrToDouble(value);
   }
   FileClose(handle);

   if (out.id == "" || out.symbol == "" || out.direction == -1 ||
       out.zoneLow <= 0 || out.zoneHigh <= 0 || out.sl <= 0 || out.tp1 <= 0)
   {
      Print("Telegram Signal EA: ignoring malformed signal file ", relPath);
      return false;
   }
   return true;
}

// --- Entry -----------------------------------------------------------------------

void TryEnterZone(int i)
{
   if (ZoneExpiryHours > 0 && (TimeCurrent() - signals[i].created) > ZoneExpiryHours * 3600)
   {
      signals[i].cancelled = true;
      Print("Telegram Signal EA: zone watch expired for signal ", signals[i].id);
      return;
   }

   if (!(Bid >= signals[i].zoneLow && Bid <= signals[i].zoneHigh))
      return; // price hasn't traded into the zone yet

   double lots = CalculateLotSize();
   if (lots <= 0)
   {
      Print("Telegram Signal EA: skip signal ", signals[i].id, " - computed lot size is 0");
      return;
   }

   // Final TP is whichever staged level was actually provided, so the broker still
   // auto-closes the remainder even if the EA is offline when the last TP is hit.
   double finalTp = signals[i].tp3 > 0 ? signals[i].tp3 : (signals[i].tp2 > 0 ? signals[i].tp2 : signals[i].tp1);
   double price   = (signals[i].direction == OP_BUY) ? Ask : Bid;

   ResetLastError();
   int ticket = OrderSend(EffectiveSymbol(), signals[i].direction, lots, price, Slippage,
                          signals[i].sl, finalTp, signals[i].id, MagicNumber, 0,
                          signals[i].direction == OP_BUY ? clrLime : clrRed);
   if (ticket < 0)
   {
      Print("Telegram Signal EA: OrderSend failed for signal ", signals[i].id, ", error ", GetLastError());
      return;
   }

   signals[i].ticket   = ticket;
   signals[i].origLots = lots;
   Print("Telegram Signal EA: opened ", (signals[i].direction == OP_BUY ? "buy" : "sell"),
         " ticket=", ticket, " lots=", lots, " signal=", signals[i].id, " sl=", signals[i].sl, " tp=", finalTp);
}

double CalculateLotSize()
{
   double lots = (FixedLot > 0) ? FixedLot : (AccountBalance() / 1000.0) * LotPer1000Balance;

   double minLot  = MarketInfo(EffectiveSymbol(), MODE_MINLOT);
   double maxLot  = MarketInfo(EffectiveSymbol(), MODE_MAXLOT);
   double lotStep = MarketInfo(EffectiveSymbol(), MODE_LOTSTEP);
   if (lotStep > 0)
      lots = MathFloor(lots / lotStep) * lotStep;
   lots = MathMax(minLot, MathMin(maxLot, lots));
   return lots;
}

// --- Position management (staged TP1/TP2 partial closes, TP3 = broker order TP) --

void ManageOpenSignal(int i)
{
   if (!OrderSelect(signals[i].ticket, SELECT_BY_TICKET) || OrderCloseTime() != 0)
   {
      signals[i].complete = true; // closed by SL/TP/manual intervention - nothing left to manage
      return;
   }

   int    dir       = signals[i].direction;
   double markPrice = (dir == OP_BUY) ? Bid : Ask;

   if (!signals[i].tp1Done && signals[i].tp1 > 0 && ReachedLevel(dir, markPrice, signals[i].tp1))
   {
      if (PartialClose(i, signals[i].origLots / 3.0))
      {
         signals[i].tp1Done = true;
         if (MoveSLToBreakEvenAfterTP1)
            ApplyBreakEven(i);
      }
   }
   else if (signals[i].tp1Done && !signals[i].tp2Done && signals[i].tp2 > 0 &&
            ReachedLevel(dir, markPrice, signals[i].tp2))
   {
      if (PartialClose(i, signals[i].origLots / 3.0))
         signals[i].tp2Done = true;
   }
}

bool ReachedLevel(int direction, double markPrice, double level)
{
   return (direction == OP_BUY) ? (markPrice >= level) : (markPrice <= level);
}

bool PartialClose(int i, double requestedLots)
{
   if (!OrderSelect(signals[i].ticket, SELECT_BY_TICKET))
      return false;

   double minLot      = MarketInfo(EffectiveSymbol(), MODE_MINLOT);
   double lotStep     = MarketInfo(EffectiveSymbol(), MODE_LOTSTEP);
   double currentLots  = OrderLots();

   double closeLots = requestedLots;
   if (lotStep > 0)
      closeLots = MathFloor(closeLots / lotStep) * lotStep;
   if (closeLots < minLot)
      return false; // too small to close without leaving/creating dust below the broker minimum

   double remainder = currentLots - closeLots;
   if (remainder > 0 && remainder < minLot)
      return false; // would leave an unclosable sliver - let it ride to the final TP instead

   double closePrice = (signals[i].direction == OP_BUY) ? Bid : Ask;
   ResetLastError();
   bool ok = OrderClose(signals[i].ticket, closeLots, closePrice, Slippage, clrYellow);
   if (!ok)
   {
      Print("Telegram Signal EA: partial close failed for signal ", signals[i].id, ", error ", GetLastError());
      return false;
   }
   Print("Telegram Signal EA: partial close ", closeLots, " lots for signal ", signals[i].id);
   return true;
}

// Moves SL to entry +/- BreakEvenOffsetPrice, mirroring _maybe_apply_break_even_stop()
// in trading_bot/mt5_execution.py - only moves the stop if that's more protective.
void ApplyBreakEven(int i)
{
   if (!OrderSelect(signals[i].ticket, SELECT_BY_TICKET))
      return;

   double entry      = OrderOpenPrice();
   double currentSl   = OrderStopLoss();
   double desiredSl   = (signals[i].direction == OP_BUY) ? (entry + BreakEvenOffsetPrice) : (entry - BreakEvenOffsetPrice);
   bool   moreProtective = (signals[i].direction == OP_BUY) ? (currentSl <= 0 || desiredSl > currentSl)
                                                             : (currentSl <= 0 || desiredSl < currentSl);
   if (!moreProtective)
      return;

   ResetLastError();
   if (!OrderModify(OrderTicket(), entry, desiredSl, OrderTakeProfit(), 0, clrBlue))
      Print("Telegram Signal EA: break-even OrderModify failed for signal ", signals[i].id, ", error ", GetLastError());
   else
      Print("Telegram Signal EA: break-even applied for signal ", signals[i].id, " new_sl=", desiredSl);
}

// --- State persistence (survives EA/terminal restarts) ---------------------------

void SaveState()
{
   int handle = FileOpen(StateFileName, FILE_WRITE | FILE_TXT | FILE_COMMON);
   if (handle == INVALID_HANDLE)
   {
      Print("Telegram Signal EA: failed to open state file for writing, error ", GetLastError());
      return;
   }

   for (int i = 0; i < ArraySize(signals); i++)
   {
      if (signals[i].cancelled || signals[i].complete)
         continue; // finished watches don't need to survive a restart

      ZoneSignal s = signals[i];
      string line = s.id + "|" + s.symbol + "|" + (s.direction == OP_BUY ? "BUY" : "SELL") + "|" +
                    DoubleToString(s.zoneLow, 5) + "|" + DoubleToString(s.zoneHigh, 5) + "|" +
                    DoubleToString(s.sl, 5) + "|" + DoubleToString(s.tp1, 5) + "|" +
                    DoubleToString(s.tp2, 5) + "|" + DoubleToString(s.tp3, 5) + "|" +
                    IntegerToString((int)s.created) + "|" + IntegerToString(s.ticket) + "|" +
                    DoubleToString(s.origLots, 2) + "|" + (s.tp1Done ? "1" : "0") + "|" +
                    (s.tp2Done ? "1" : "0");
      FileWrite(handle, line);
   }
   FileClose(handle);
}

void LoadState()
{
   ArrayResize(signals, 0);
   if (!FileIsExist(StateFileName, FILE_COMMON))
      return;

   int handle = FileOpen(StateFileName, FILE_READ | FILE_TXT | FILE_COMMON);
   if (handle == INVALID_HANDLE)
      return;

   while (!FileIsEnding(handle))
   {
      string line = FileReadString(handle);
      if (StringLen(line) == 0)
         continue;

      string parts[];
      int count = StringSplit(line, '|', parts);
      if (count < 13)
         continue;

      int idx = ArraySize(signals);
      ArrayResize(signals, idx + 1);
      signals[idx].id        = parts[0];
      signals[idx].symbol    = parts[1];
      signals[idx].direction = (parts[2] == "BUY") ? OP_BUY : OP_SELL;
      signals[idx].zoneLow   = StrToDouble(parts[3]);
      signals[idx].zoneHigh  = StrToDouble(parts[4]);
      signals[idx].sl        = StrToDouble(parts[5]);
      signals[idx].tp1       = StrToDouble(parts[6]);
      signals[idx].tp2       = StrToDouble(parts[7]);
      signals[idx].tp3       = StrToDouble(parts[8]);
      signals[idx].created   = (datetime)StrToInteger(parts[9]);
      signals[idx].ticket    = (int)StrToInteger(parts[10]);
      signals[idx].origLots  = StrToDouble(parts[11]);
      signals[idx].tp1Done   = (parts[12] == "1");
      signals[idx].tp2Done   = (count > 13 && parts[13] == "1");
      signals[idx].cancelled = false;
      signals[idx].complete  = false;
   }
   FileClose(handle);
}

// After a restart, drop any restored watch whose ticket no longer exists/is closed
// so it doesn't sit around forever trying to manage a position that's already gone.
void ReconcileTickets()
{
   for (int i = 0; i < ArraySize(signals); i++)
   {
      if (signals[i].ticket == 0)
         continue;
      if (!OrderSelect(signals[i].ticket, SELECT_BY_TICKET) || OrderCloseTime() != 0)
         signals[i].complete = true;
   }
}
