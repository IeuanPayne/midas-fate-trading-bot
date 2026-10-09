#property strict
#property script_show_confirm false
#property description "One-shot diagnostic: prints the exact timestamp/OHLC for a given bar shift, so you can locate the equivalent bar on TradingView without counting candles by hand."

input int BarsBack   = 200; // 0 = current forming bar, 200 = the bar 200 candles back
input int AnchorEmaLen = 200; // must match the EA/indicator's AnchorEmaLen to be a valid comparison

void OnStart()
{
   if (BarsBack < 0 || BarsBack >= Bars)
   {
      Print("PB-EMA BarInspector: BarsBack ", BarsBack, " is out of range (Bars=", Bars, ")");
      return;
   }
   double anchorHigh  = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, BarsBack);
   double anchorClose = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, BarsBack);
   Print("PB-EMA BarInspector: ", Symbol(), " ", EnumToString((ENUM_TIMEFRAMES) Period()),
         " shift=", BarsBack,
         " time=", TimeToString(Time[BarsBack], TIME_DATE | TIME_MINUTES),
         " open=", Open[BarsBack],
         " high=", High[BarsBack],
         " low=", Low[BarsBack],
         " close=", Close[BarsBack],
         " anchorHighEma=", anchorHigh,
         " anchorCloseEma=", anchorClose);
}
