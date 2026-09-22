#property strict
#property description "One-shot script: dumps closed order history (incl. magic number, comment, timeframe-agnostic fields) to a CSV so trades can be grouped by the magic number each chart timeframe used - MT4's Journal log doesn't record magic number/comment at all."

input string TargetSymbol   = "XAUUSD"; // "" = all symbols
input string OutputFileName = "pb_ema_trade_history.csv";

void OnStart()
{
   int handle = FileOpen(OutputFileName, FILE_WRITE | FILE_CSV, ',');
   if (handle == INVALID_HANDLE)
   {
      Print("PB-EMA history export: failed to open ", OutputFileName, ", error ", GetLastError());
      return;
   }

   FileWrite(handle, "ticket", "magic", "symbol", "type", "lots", "open_time", "open_price",
             "close_time", "close_price", "sl", "tp", "profit", "swap", "commission", "comment");

   int written = 0;
   for (int i = 0; i < OrdersHistoryTotal(); i++)
   {
      if (!OrderSelect(i, SELECT_BY_POS, MODE_HISTORY))
         continue;
      if (OrderType() != OP_BUY && OrderType() != OP_SELL)
         continue; // skip balance/credit adjustment entries
      if (TargetSymbol != "" && OrderSymbol() != TargetSymbol)
         continue;

      FileWrite(handle, OrderTicket(), OrderMagicNumber(), OrderSymbol(),
                OrderType() == OP_BUY ? "buy" : "sell", OrderLots(),
                TimeToString(OrderOpenTime(), TIME_DATE | TIME_SECONDS), OrderOpenPrice(),
                TimeToString(OrderCloseTime(), TIME_DATE | TIME_SECONDS), OrderClosePrice(),
                OrderStopLoss(), OrderTakeProfit(), OrderProfit(), OrderSwap(), OrderCommission(),
                OrderComment());
      written++;
   }

   FileClose(handle);
   Print("PB-EMA history export: wrote ", written, " closed orders to MQL4/Files/", OutputFileName);
}
