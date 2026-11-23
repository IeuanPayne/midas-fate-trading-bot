#property strict
#property version "1.01"
// Attach to your broker's XAUUSD chart (suffixes supported). Signals always H1.
// Entry: close[2] <= EMA[2], close[1] > EMA[1] for buy; inverse for sell.
// Executes on first tick of new H1 bar, not at the historical closing price.
// Stops/targets only; opposite signals do not close existing positions.
// Risk excludes commissions, swaps and gaps; validate broker tick values on demo.
input int    EMAPeriod=50;
input double RiskPercent=0.5;
input int    SwingLookback=10;
input double StopBufferPrice=1.0; // XAUUSD price units: 1.0 = $1 in gold price
input double RewardRisk=2.0;
input double MaxSpreadPrice=0.60;
input int    SlippagePoints=30;   // Broker points, not gold pips
input bool   RequireEMASlope=false;
input int    MagicNumber=501017;
datetime lastBar=0;

int OnInit()
{
   if(StringFind(Symbol(),"XAUUSD")<0) {
      Print("Use the broker XAUUSD symbol/chart."); return(INIT_FAILED);
   }
   if(EMAPeriod<2 || SwingLookback<2 || RiskPercent<=0 || RiskPercent>100 ||
      StopBufferPrice<0 || RewardRisk<=0 || MaxSpreadPrice<=0 || SlippagePoints<0)
      return(INIT_PARAMETERS_INCORRECT);
   // Do not enter midway through a candle on attach/restart.
   lastBar=iTime(Symbol(),PERIOD_H1,0);
   Print("EMA50 H1 v1.01 | currency=",AccountCurrency(),
         " | balance=",DoubleToString(AccountBalance(),2),
         " | risk percent=",DoubleToString(RiskPercent,2),
         " | budget=",DoubleToString(AccountBalance()*RiskPercent/100.0,2));
   return(INIT_SUCCEEDED);
}

bool HasExposure()
{
   // Any order on this symbol blocks entry, including manual/pending orders.
   for(int i=OrdersTotal()-1;i>=0;i--)
      if(OrderSelect(i,SELECT_BY_POS,MODE_TRADES) && OrderSymbol()==Symbol()) return(true);
   return(false);
}

double RoundPrice(double value,double tick,bool up)
{
   double n=value/tick;
   return(NormalizeDouble((up?MathCeil(n):MathFloor(n))*tick,Digits));
}

void OnTick()
{
   if(iBars(Symbol(),PERIOD_H1)<EMAPeriod+SwingLookback+5) return;
   datetime current=iTime(Symbol(),PERIOD_H1,0);
   if(current==0 || current==lastBar) return;
   if(lastBar==0) { lastBar=current; return; }
   lastBar=current; // One attempt per signal; no stale signals or retry loop.
   if(!IsTradeAllowed() || HasExposure()) return;
   // Skip delayed ticks more than 2 minutes after a new candle starts.
   if(TimeCurrent()-current>120) { Print("Skipped delayed signal"); return; }
   double e1=iMA(NULL,PERIOD_H1,EMAPeriod,0,MODE_EMA,PRICE_CLOSE,1);
   double e2=iMA(NULL,PERIOD_H1,EMAPeriod,0,MODE_EMA,PRICE_CLOSE,2);
   double c1=iClose(NULL,PERIOD_H1,1),c2=iClose(NULL,PERIOD_H1,2);
   int side=-1;
   if(c2<=e2 && c1>e1 && (!RequireEMASlope || e1>e2)) side=OP_BUY;
   if(c2>=e2 && c1<e1 && (!RequireEMASlope || e1<e2)) side=OP_SELL;
   if(side<0) return;
   RefreshRates();
   if(Ask<=Bid || Ask-Bid>MaxSpreadPrice) { Print("Spread filter"); return; }
   // SYMBOL_TRADE_TICK_SIZE is a price increment, avoiding pip/digit assumptions.
   double tick=SymbolInfoDouble(Symbol(),SYMBOL_TRADE_TICK_SIZE);
   double value=MarketInfo(Symbol(),MODE_TICKVALUE);
   double step=MarketInfo(Symbol(),MODE_LOTSTEP);
   if(tick<=0 || value<=0 || step<=0) { Print("Invalid broker contract data"); return; }
   double entry=(side==OP_BUY?Ask:Bid),sl=0,tp=0;
   if(side==OP_BUY) {
      int low=iLowest(NULL,PERIOD_H1,MODE_LOW,SwingLookback,1);
      if(low<1) return;
      sl=RoundPrice(iLow(NULL,PERIOD_H1,low)-StopBufferPrice,tick,false);
      if(sl>=Bid) return;
      tp=RoundPrice(entry+(entry-sl)*RewardRisk,tick,true);
   } else {
      int high=iHighest(NULL,PERIOD_H1,MODE_HIGH,SwingLookback,1);
      if(high<1) return;
      sl=RoundPrice(iHigh(NULL,PERIOD_H1,high)+StopBufferPrice,tick,true);
      if(sl<=Ask) return;
      tp=RoundPrice(entry-(sl-entry)*RewardRisk,tick,false);
   }
   double minDistance=MarketInfo(Symbol(),MODE_STOPLEVEL)*Point;
   if((side==OP_BUY && (Bid-sl<minDistance || tp-Bid<minDistance)) ||
      (side==OP_SELL && (sl-Ask<minDistance || Ask-tp<minDistance))) {
      Print("Stops too close; signal skipped"); return;
   }
   double budget=AccountBalance()*RiskPercent/100.0;
   // Reserve requested slippage in sizing; this is not a guaranteed loss cap.
   double lossPerLot=(MathAbs(entry-sl)+SlippagePoints*Point)/tick*value;
   double minLot=MarketInfo(Symbol(),MODE_MINLOT);
   double minLotRisk=minLot*lossPerLot;
   Print("Sizing | ",(side==OP_BUY?"BUY":"SELL"),
         " | currency=",AccountCurrency(),
         " | balance=",DoubleToString(AccountBalance(),2),
         " | budget=",DoubleToString(budget,2),
         " | entry=",DoubleToString(entry,Digits),
         " | SL=",DoubleToString(sl,Digits),
         " | stop price distance=",DoubleToString(MathAbs(entry-sl),Digits),
         " | tick size=",DoubleToString(tick,8),
         " | tick value per lot=",DoubleToString(value,8),
         " | min lot=",DoubleToString(minLot,4),
         " | min lot risk incl slippage allowance=",DoubleToString(minLotRisk,2),
         " | raw lots=",DoubleToString(budget/lossPerLot,6));
   double lots=MathFloor(MathMin(budget/lossPerLot,MarketInfo(Symbol(),MODE_MAXLOT))/step+1e-9)*step;
   lots=NormalizeDouble(lots,8);
   if(lots<MarketInfo(Symbol(),MODE_MINLOT)) {
      Print("Skipped: minimum lot risk ",DoubleToString(minLotRisk,2)," ",AccountCurrency(),
            " exceeds budget ",DoubleToString(budget,2),
            ". Balance needed at current risk percent: ",
            DoubleToString(minLotRisk*100.0/RiskPercent,2)," ",AccountCurrency(),
            " (estimate excludes commission, swap and gaps)."); return;
   }
   ResetLastError();
   double margin=AccountFreeMarginCheck(Symbol(),side,lots);
   if(margin<=0 || GetLastError()==134) { Print("Insufficient margin"); return; }
   ResetLastError();
   // Send with protective stops. Never fall back to an unprotected order.
   int ticket=OrderSend(Symbol(),side,lots,NormalizeDouble(entry,Digits),SlippagePoints,
                        sl,tp,"EMA50 H1",MagicNumber,0,clrNONE);
   if(ticket<0) Print("OrderSend failed: ",GetLastError(),"; signal not retried");
   else Print("Opened ",ticket," lots=",lots," planned risk=",lots*lossPerLot);
}
