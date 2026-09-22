//+------------------------------------------------------------------+
//| PB-EMA XAUUSD v10.3.7 - Dynamic Lots After Each TP + Debug (MT5 EA)      |
//| Conversion of the TradingView/Pine strategy discussed in chat.   |
//| Intended for XAUUSD M15, preferably on a HEDGING MT5 account.    |
//+------------------------------------------------------------------+
#property strict
#property version   "10.39"
#property description "Versie 08: Versie 07 logic + stale-cleanup race fix"
#property description "M15 / 6-leg scale / P6->P3 recovery SL18 / P2+1 basket stop / audited USD red-folder calendar / +/-90m / TP3 step trail"

#include <Trade/Trade.mqh>

CTrade trade;

datetime g_lastHourlySafetyScan=0;

//====================================================================
// INPUTS
//====================================================================

input ENUM_TIMEFRAMES InpTimeframe = PERIOD_M15;

// PB-EMA
input int      InpEMALength              = 200;

// Setup geometry
input double   InpSpacing                = 3.0;
input double   InpHardSLDistance         = 25.0;
input double   InpP6RecoverySLDistance   = 18.0;
input double   InpBasketOffset           = 1.0;
input int      InpSwitchMinFill          = 4;

// Money management
input double   InpEquityPerLotStepEUR    = 500.0;
input double   InpLotPerStep             = 0.01;
input double   InpMinimumLot             = 0.01;

// Hard-SL cooldown
input int      InpCooldownMinutes        = 60;

// News filter
input bool     InpUseNewsFilter          = true;
input int      InpNewsWindowMinutes      = 90;
input bool     InpCloseBasketAtBEInNews  = true;
input double   InpNewsBasketBEProfit     = 0.0; // account-currency floating P/L threshold
input bool     InpShowStateDebug         = true;  // show state machine on Visual Mode chart

// IMPORTANT TIME SETTING:
// The news calendar below is stored in BELGIUM local time.
// Your MT5 server runs 1 hour AHEAD of Belgium (e.g. Belgium 17:45 = MT5 18:45).
// Keep this at +1 for your broker unless that relationship changes.
input int      InpBrokerVsBelgiumHours   = 1;

// Execution
input long     InpMagic                  = 5101001;
input int      InpDeviationPoints        = 30;
input bool     InpAllowNewSetups         = true;
input bool     InpVerboseLog             = true;

// Compact comparison logging (does not alter trading logic)
input bool     InpCompactCSV             = true;
input string   InpCSVTag                 = "Versie_09_6M";

// Safety
input int      InpMaxSetups              = 300;

//====================================================================
// CONSTANTS / ENUMS
//====================================================================

#define MAX_LEGS 6

enum BiasMode
{
   BIAS_AUTO = 0,
   BIAS_BUY  = 1,
   BIAS_SELL = -1
};

//====================================================================
// SETUP STRUCTURE
//====================================================================

struct SetupState
{
   bool     used;
   int      id;
   int      dir;                 // +1 long, -1 short
   double   anchor;
   double   lot;

   int      maxFilled;

   bool     tp1;
   bool     tp2;
   bool     tp3;
   bool     tp4;
   bool     tp5;

   bool     canScale;
   bool     switched;
   bool     reloadUsed;
   bool     basketRecovery;

   // Versie 07 deep-zone recovery protection. Once P5 or P6 has filled and
   // price recovers to P1 +/-1, all still-open legs are protected at their
   // individual entry +/-1. If earlier legs are stopped there before TP1,
   // stronger surviving legs inherit the vacated TP slots.
   bool     deepProtectionActive;
   bool     deepProtectionExit[MAX_LEGS];

   // v10.4.3 ratchet staircase trailing step after TP3.
   // 0 = +5 stop after TP3/+20, 1 = +10 after +30, 2 = +15 after +40, etc.
   // The value can only increase for the lifetime of the setup.
   int      tp3TrailStep;

   // v10.4.3 SAFE latch: once current live SLs guarantee the complete
   // remaining open setup >= break-even, protective/news management stops.
   // TP targets and the profit ratchet remain active.
   bool     setupSafe;

   // v10.2 recovery protection: after P6 fills and a LATER M15 bar recovers to P3,
   // remaining pre-TP1 hard stop tightens from P1 +/-25 to P1 +/-18.
   bool     p6RecoveryProtected;
   datetime p6FillBar;

   bool     everFilled[MAX_LEGS];
   bool     wasOpen[MAX_LEGS];

   ulong    positionTicket[MAX_LEGS];
   ulong    positionIdentifier[MAX_LEGS];

   double   entryPrice[MAX_LEGS];
   double   lastExitPrice[MAX_LEGS];
   double   lastExitProfit[MAX_LEGS];
};

SetupState setups[];

//====================================================================
// GLOBAL STRATEGY STATE
//====================================================================

int      g_nextSetupID      = 1;
int      g_blockerSetupID   = 0;
int      g_biasOverride     = BIAS_AUTO;

bool     g_pendingP1        = false;
int      g_pendingSetupID   = 0;
int      g_pendingDir       = 0;
double   g_pendingLot       = 0.0;
ulong    g_pendingP1Ticket  = 0;

bool     g_reloadWaitConfirm = false;
bool     g_reloadArmed       = false;
int      g_reloadDir         = 0;

// Explicit persistent recovery direction after a valid hard-SL/basket switch.
// +1 = next valid recovery must be BUY, -1 = SELL, 0 = no recovery lock.
int      g_recoveryDir       = 0;
int      g_recoveryFromSetup = 0;

datetime g_cooldownUntil     = 0;
datetime g_lastM15Bar        = 0;
datetime g_lastArmBar        = 0;
datetime g_lastGeneralWatchdog30 = 0;

// v10.3.2 news state: detect the end of the +/-90m blackout.
bool     g_wasInNewsWindow   = false;
bool     g_postNewsResetPending = false;
datetime g_lastPostNewsResetEvent = 0;
string   g_debugLastAction = "INIT";

int      g_emaHighHandle     = INVALID_HANDLE;
int      g_emaCloseHandle    = INVALID_HANDLE;

//====================================================================
// COMPACT CSV LOGGING - FILE_COMMON\Files
//====================================================================
int      g_eventCsvHandle = INVALID_HANDLE;
int      g_dailyCsvHandle = INVALID_HANDLE;
datetime g_lastCsvDay     = 0;
double   g_csvHWM         = 0.0;

string CsvSafe(string v)
{
   StringReplace(v,";",",");
   StringReplace(v,"\r"," ");
   StringReplace(v,"\n"," ");
   return v;
}

void OpenCompactCSV()
{
   if(!InpCompactCSV) return;
   string ev=InpCSVTag+"_events.csv";
   string dy=InpCSVTag+"_daily.csv";
   g_eventCsvHandle=FileOpen(ev,FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON,';');
   if(g_eventCsvHandle!=INVALID_HANDLE)
   {
      if(FileSize(g_eventCsvHandle)==0)
         FileWrite(g_eventCsvHandle,"Time","Event","Balance","Equity");
      FileSeek(g_eventCsvHandle,0,SEEK_END);
   }
   g_dailyCsvHandle=FileOpen(dy,FILE_READ|FILE_WRITE|FILE_CSV|FILE_ANSI|FILE_COMMON,';');
   if(g_dailyCsvHandle!=INVALID_HANDLE)
   {
      if(FileSize(g_dailyCsvHandle)==0)
         FileWrite(g_dailyCsvHandle,"Date","Balance","Equity","HWM_Equity","DrawdownPct");
      FileSeek(g_dailyCsvHandle,0,SEEK_END);
   }
   g_csvHWM=AccountInfoDouble(ACCOUNT_EQUITY);
}

void CompactEvent(string msg)
{
   if(!InpCompactCSV || g_eventCsvHandle==INVALID_HANDLE) return;
   FileWrite(g_eventCsvHandle,TimeToString(TimeCurrent(),TIME_DATE|TIME_SECONDS),CsvSafe(msg),
             DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE),2),
             DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY),2));
   FileFlush(g_eventCsvHandle);
}

void CompactDailySnapshot()
{
   if(!InpCompactCSV || g_dailyCsvHandle==INVALID_HANDLE) return;
   double eq=AccountInfoDouble(ACCOUNT_EQUITY);
   if(eq>g_csvHWM) g_csvHWM=eq;
   MqlDateTime dt; TimeToStruct(TimeCurrent(),dt);
   datetime day=StringToTime(IntegerToString(dt.year)+"."+IntegerToString(dt.mon)+"."+IntegerToString(dt.day));
   if(day==g_lastCsvDay) return;
   g_lastCsvDay=day;
   double dd=(g_csvHWM>0.0 ? (g_csvHWM-eq)/g_csvHWM*100.0 : 0.0);
   FileWrite(g_dailyCsvHandle,TimeToString(day,TIME_DATE),
             DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE),2),DoubleToString(eq,2),
             DoubleToString(g_csvHWM,2),DoubleToString(dd,4));
   FileFlush(g_dailyCsvHandle);
}

//====================================================================
// NEWS STORAGE
//====================================================================

datetime g_newsBelgium[];

//====================================================================
// BASIC HELPERS
//====================================================================

void Log(string msg)
{
   if(InpVerboseLog)
      Print("[PBEMA] ", msg);
   CompactEvent(msg);
}

string EntryComment(int sid,int leg)
{
   return "S" + IntegerToString(sid) + "-P" + IntegerToString(leg);
}

string SetupComment(int sid)
{
   return "S" + IntegerToString(sid);
}


// Parse EA entry comments in the strict form S<setup>-P<leg>.
// This lets the EA identify and remove orphaned pending orders safely.
bool ParseEntryComment(string comment,int &sid,int &leg)
{
   sid=0;
   leg=0;

   if(StringLen(comment)<5 || StringSubstr(comment,0,1)!="S")
      return false;

   int p=StringFind(comment,"-P");
   if(p<=1)
      return false;

   string sidTxt=StringSubstr(comment,1,p-1);
   string legTxt=StringSubstr(comment,p+2);
   sid=(int)StringToInteger(sidTxt);
   leg=(int)StringToInteger(legTxt);

   return (sid>0 && leg>=1 && leg<=MAX_LEGS);
}

double NormalizePrice(double price)
{
   int digits=(int)SymbolInfoInteger(_Symbol,SYMBOL_DIGITS);
   return NormalizeDouble(price,digits);
}

double NormalizeVolume(double lots)
{
   double minv=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MIN);
   double maxv=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_MAX);
   double step=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP);

   lots=MathMax(lots,MathMax(minv,InpMinimumLot));
   lots=MathMin(lots,maxv);

   if(step>0.0)
      lots=MathFloor(lots/step+1e-9)*step;

   int vd=2;
   if(step==1.0) vd=0;
   else if(step==0.1) vd=1;
   else if(step==0.01) vd=2;
   else if(step==0.001) vd=3;

   return NormalizeDouble(lots,vd);
}

double CalcLots()
{
   double eq=AccountInfoDouble(ACCOUNT_EQUITY);
   double blocks=MathFloor(eq/InpEquityPerLotStepEUR);
   double lots=blocks*InpLotPerStep;
   return NormalizeVolume(MathMax(lots,InpMinimumLot));
}

datetime BelgiumToServer(datetime belgiumTime)
{
   return belgiumTime + InpBrokerVsBelgiumHours*3600;
}

datetime MakeBelgiumTime(int y,int mon,int d,int h,int m)
{
   MqlDateTime dt;
   ZeroMemory(dt);
   dt.year=y;
   dt.mon=mon;
   dt.day=d;
   dt.hour=h;
   dt.min=m;
   dt.sec=0;
   return StructToTime(dt);
}

bool InCooldown()
{
   return (g_cooldownUntil>0 && TimeCurrent()<g_cooldownUntil);
}

bool IsHedgingAccount()
{
   long mm=AccountInfoInteger(ACCOUNT_MARGIN_MODE);
   return (mm==ACCOUNT_MARGIN_MODE_RETAIL_HEDGING);
}

//====================================================================
// NEWS CALENDAR
// Full 12-month high-impact USD list used in Pine v10.3:
// 14 Sep 2025 -> 14 Sep 2026.
// Stored in BELGIUM LOCAL TIME.
// Runtime conversion: broker server = Belgium + InpBrokerVsBelgiumHours.
// User's broker setting: Belgium 17:45 = MT5 18:45 -> +1 hour.
//====================================================================

void AddNewsBelgium(int y,int mon,int d,int h,int m)
{
   int n=ArraySize(g_newsBelgium);
   ArrayResize(g_newsBelgium,n+1);
   g_newsBelgium[n]=MakeBelgiumTime(y,mon,d,h,m);
}

void BuildNewsCalendar()
{
   ArrayResize(g_newsBelgium,0);

   // TEST BASE NEWS WINDOW ONLY: 01 SEP 2025 -> 28 FEB 2026 (6 months)
   // Stored in BELGIUM LOCAL TIME. Trading logic outside this calendar is unchanged.

   // SEPTEMBER 2025
   AddNewsBelgium(2025,9,2,16,0);   // ISM Manufacturing PMI
   AddNewsBelgium(2025,9,3,16,0);   // JOLTS Job Openings
   AddNewsBelgium(2025,9,4,14,15);  // ADP Non-Farm Employment Change
   AddNewsBelgium(2025,9,4,14,30);  // Unemployment Claims / labor cluster
   AddNewsBelgium(2025,9,4,16,0);   // ISM Services PMI
   AddNewsBelgium(2025,9,5,14,30);  // NFP / Unemployment / Average Hourly Earnings
   AddNewsBelgium(2025,9,9,16,0);   // Prelim Benchmark Payrolls Revision
   AddNewsBelgium(2025,9,10,14,30); // PPI / Core PPI
   AddNewsBelgium(2025,9,11,14,30); // CPI / Core CPI / Unemployment Claims
   AddNewsBelgium(2025,9,12,16,0);  // Prelim UoM Sentiment + Inflation Expectations
   AddNewsBelgium(2025,9,16,14,30);
   AddNewsBelgium(2025,9,17,20,0);
   AddNewsBelgium(2025,9,17,20,30);
   AddNewsBelgium(2025,9,25,14,30);
   AddNewsBelgium(2025,9,26,14,30);
   AddNewsBelgium(2025,9,30,16,0);

   // OCTOBER 2025
   AddNewsBelgium(2025,10,1,14,15);
   AddNewsBelgium(2025,10,1,16,0);
   AddNewsBelgium(2025,10,3,16,0);
   AddNewsBelgium(2025,10,10,16,0); // Prelim UoM Consumer Sentiment + Inflation Expectations
   AddNewsBelgium(2025,10,24,14,30);
   AddNewsBelgium(2025,10,29,19,0);
   AddNewsBelgium(2025,10,29,19,30);

   // NOVEMBER 2025
   AddNewsBelgium(2025,11,3,16,0);
   AddNewsBelgium(2025,11,5,14,15);
   AddNewsBelgium(2025,11,5,16,0);
   AddNewsBelgium(2025,11,7,16,0);  // Prelim UoM Consumer Sentiment + Inflation Expectations
   AddNewsBelgium(2025,11,20,14,30);
   AddNewsBelgium(2025,11,25,14,30);

   // DECEMBER 2025
   AddNewsBelgium(2025,12,1,16,0);
   AddNewsBelgium(2025,12,3,14,15);
   AddNewsBelgium(2025,12,3,16,0);
   AddNewsBelgium(2025,12,5,16,0);
   AddNewsBelgium(2025,12,9,16,0);
   AddNewsBelgium(2025,12,10,20,0);
   AddNewsBelgium(2025,12,10,20,30);
   AddNewsBelgium(2025,12,16,14,30);

   // JANUARY 2026
   AddNewsBelgium(2026,1,5,16,0);
   AddNewsBelgium(2026,1,7,14,15);
   AddNewsBelgium(2026,1,7,16,0);
   AddNewsBelgium(2026,1,9,14,30);
   AddNewsBelgium(2026,1,9,16,0); // Prelim UoM Consumer Sentiment + Inflation Expectations
   AddNewsBelgium(2026,1,13,14,30);
   AddNewsBelgium(2026,1,14,14,30);
   AddNewsBelgium(2026,1,28,20,0);
   AddNewsBelgium(2026,1,28,20,30);
   AddNewsBelgium(2026,1,29,14,30);
   AddNewsBelgium(2026,1,30,14,30);

   // FEBRUARY 2026
   AddNewsBelgium(2026,2,2,16,0);
   AddNewsBelgium(2026,2,4,14,15);
   AddNewsBelgium(2026,2,4,16,0);
   AddNewsBelgium(2026,2,6,14,30);
   AddNewsBelgium(2026,2,6,16,0); // Prelim UoM Consumer Sentiment + Inflation Expectations
   AddNewsBelgium(2026,2,11,14,30);
   AddNewsBelgium(2026,2,13,14,30);
   AddNewsBelgium(2026,2,18,14,30);
   AddNewsBelgium(2026,2,27,14,30);
}

bool InNewsWindow(datetime serverTime)
{
   if(!InpUseNewsFilter)
      return false;

   int window=InpNewsWindowMinutes*60;

   for(int i=0;i<ArraySize(g_newsBelgium);i++)
   {
      datetime eventServer=BelgiumToServer(g_newsBelgium[i]);
      if(MathAbs((long)(serverTime-eventServer))<=window)
         return true;
   }
   return false;
}

//====================================================================
// SETUP ARRAY HELPERS
//====================================================================

int FindSetupIndex(int sid)
{
   for(int i=0;i<ArraySize(setups);i++)
      if(setups[i].used && setups[i].id==sid)
         return i;
   return -1;
}

int CreateSetup(int sid,int dir,double anchor,double lot)
{
   if(ArraySize(setups)>=InpMaxSetups)
   {
      Log("Maximum number of stored setups reached.");
      return -1;
   }

   int n=ArraySize(setups);
   ArrayResize(setups,n+1);

   setups[n].used=true;
   setups[n].id=sid;
   setups[n].dir=dir;
   setups[n].anchor=anchor;
   setups[n].lot=lot;
   setups[n].maxFilled=1;

   setups[n].tp1=false;
   setups[n].tp2=false;
   setups[n].tp3=false;
   setups[n].tp4=false;
   setups[n].tp5=false;

   setups[n].canScale=true;
   setups[n].switched=false;
   setups[n].reloadUsed=false;
   setups[n].basketRecovery=false;
   setups[n].deepProtectionActive=false;
   setups[n].p6RecoveryProtected=false;
   setups[n].p6FillBar=0;

   for(int p=0;p<MAX_LEGS;p++)
   {
      setups[n].everFilled[p]=false;
      setups[n].wasOpen[p]=false;
      setups[n].deepProtectionExit[p]=false;
      setups[n].positionTicket[p]=0;
      setups[n].positionIdentifier[p]=0;
      setups[n].entryPrice[p]=0.0;
      setups[n].lastExitPrice[p]=0.0;
      setups[n].lastExitProfit[p]=0.0;
   }

   setups[n].everFilled[0]=true;
   setups[n].entryPrice[0]=anchor;

   g_blockerSetupID=sid;

   Log("Registered setup S"+IntegerToString(sid)+" "+(dir==1?"LONG":"SHORT")+" anchor="+DoubleToString(anchor,_Digits));
   return n;
}

//====================================================================
// EMA / PB HELPERS
//====================================================================

bool GetClosedBarEMA(double &emaTop,double &emaBot,double &barClose)
{
   double a[1],b[1],c[1];

   if(CopyBuffer(g_emaHighHandle,0,1,1,a)!=1)
      return false;

   if(CopyBuffer(g_emaCloseHandle,0,1,1,b)!=1)
      return false;

   if(CopyClose(_Symbol,InpTimeframe,1,1,c)!=1)
      return false;

   emaTop=a[0];
   emaBot=b[0];
   barClose=c[0];
   return true;
}

int ClosedBarPB()
{
   double top,bot,c;
   if(!GetClosedBarEMA(top,bot,c))
      return 0;

   if(c>top) return 1;
   if(c<bot) return -1;
   return 0;
}

bool GetCurrentPendingEMA(int dir,double &price)
{
   // Pending limits are refreshed on a NEW M15 bar using the EMA
   // calculated from the just-closed bar, matching bar-close Pine logic.
   double top,bot,c;
   if(!GetClosedBarEMA(top,bot,c))
      return false;

   price=(dir==1 ? top : bot);
   price=NormalizePrice(price);
   return true;
}

// Forward declarations used by stale-order validation.
int FindSetupIndex(int sid);
bool SetupHasAnyOpen(int idx);

//====================================================================
// POSITION / ORDER LOOKUPS
//====================================================================

bool FindOpenPositionByComment(string comment,ulong &ticket,ulong &identifier,double &entryPrice,double &volume)
{
   for(int i=PositionsTotal()-1;i>=0;i--)
   {
      ulong t=PositionGetTicket(i);
      if(t==0) continue;
      if(!PositionSelectByTicket(t)) continue;

      if(PositionGetString(POSITION_SYMBOL)!=_Symbol) continue;
      if((long)PositionGetInteger(POSITION_MAGIC)!=InpMagic) continue;
      if(PositionGetString(POSITION_COMMENT)!=comment) continue;

      ticket=t;
      identifier=(ulong)PositionGetInteger(POSITION_IDENTIFIER);
      entryPrice=PositionGetDouble(POSITION_PRICE_OPEN);
      volume=PositionGetDouble(POSITION_VOLUME);
      return true;
   }
   return false;
}

bool FindPendingOrderByComment(string comment,ulong &ticket)
{
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      ulong t=OrderGetTicket(i);
      if(t==0) continue;

      if(OrderGetString(ORDER_SYMBOL)!=_Symbol) continue;
      if((long)OrderGetInteger(ORDER_MAGIC)!=InpMagic) continue;
      if(OrderGetString(ORDER_COMMENT)!=comment) continue;

      ENUM_ORDER_STATE st=(ENUM_ORDER_STATE)OrderGetInteger(ORDER_STATE);
      if(st==ORDER_STATE_PLACED || st==ORDER_STATE_PARTIAL)
      {
         ticket=t;
         return true;
      }
   }
   return false;
}

void CancelOrderTicket(ulong ticket)
{
   if(ticket==0) return;
   if(OrderSelect(ticket))
      trade.OrderDelete(ticket);
}

void CancelOrderByComment(string comment)
{
   ulong t=0;
   if(FindPendingOrderByComment(comment,t))
      trade.OrderDelete(t);
}


// Decide whether an existing pending order still belongs to a live strategy state.
// Important: older setup IDs are NOT automatically stale because TP2 can allow
// overlapping same-direction setups. We validate the exact setup/leg instead.
bool PendingOrderStillValid(int sid,int leg)
{
   // The one globally armed P1 is valid only while its exact pending state exists.
   if(leg==1)
      return (g_pendingP1 && g_pendingSetupID==sid);

   int idx=FindSetupIndex(sid);
   if(idx<0)
      return false;

   SetupState s=setups[idx];
   int p=leg-1;

   if(!s.used || s.switched || !s.canScale || s.tp1)
      return false;

   // Once a leg has ever filled, a second pending order for that leg is forbidden.
   if(s.everFilled[p])
      return false;

   // Versie 08 cleanup fix:
   // Do NOT invalidate P2-P6 solely because the cached wasOpen[] snapshot is
   // temporarily false during nested OnTradeTransaction callbacks. During the
   // creation/fill sequence MT5 can call MainCycle() before that snapshot is
   // fully synchronized; the old check then deleted P2-P6 and MaintainScaleOrders()
   // immediately recreated them, causing the visible 1<->6 order flicker/loop.
   // Ownership is already protected above by used/switched/canScale/tp1 and
   // everFilled. Once a setup is truly finished, those existing state paths
   // invalidate/cancel its scale orders.

   return true;
}

// Remove any EA pending limit whose setup/leg no longer has a valid owner.
// This prevents an old limit (for example S3-P1) from surviving for hours/days
// and filling later with an obsolete lot size or obsolete directional context.
int CleanupStalePendingOrders(string reason)
{
   int removed=0;

   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      ulong ticket=OrderGetTicket(i);
      if(ticket==0) continue;

      if(OrderGetString(ORDER_SYMBOL)!=_Symbol) continue;
      if((long)OrderGetInteger(ORDER_MAGIC)!=InpMagic) continue;

      ENUM_ORDER_STATE st=(ENUM_ORDER_STATE)OrderGetInteger(ORDER_STATE);
      if(st!=ORDER_STATE_PLACED && st!=ORDER_STATE_PARTIAL)
         continue;

      ENUM_ORDER_TYPE typ=(ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
      if(typ!=ORDER_TYPE_BUY_LIMIT && typ!=ORDER_TYPE_SELL_LIMIT)
         continue;

      string c=OrderGetString(ORDER_COMMENT);
      int sid=0,leg=0;
      if(!ParseEntryComment(c,sid,leg))
         continue;

      if(PendingOrderStillValid(sid,leg))
         continue;

      if(trade.OrderDelete(ticket))
      {
         removed++;
         Log("STALE ORDER REMOVED "+c+" ticket="+IntegerToString((int)ticket)+" reason="+reason);
      }
      else
      {
         Log("STALE ORDER DELETE FAILED "+c+" ticket="+IntegerToString((int)ticket)+
             " ret="+IntegerToString((int)trade.ResultRetcode()));
      }
   }

   if(removed>0)
      g_debugLastAction="STALE CLEANUP removed "+IntegerToString(removed)+" order(s): "+reason;

   return removed;
}

bool GetLastExitForPosition(ulong positionIdentifier,double &price,double &profit,ENUM_DEAL_REASON &reason)
{
   price=0.0;
   profit=0.0;
   reason=DEAL_REASON_CLIENT;

   if(positionIdentifier==0)
      return false;

   if(!HistorySelect(0,TimeCurrent()))
      return false;

   for(int i=HistoryDealsTotal()-1;i>=0;i--)
   {
      ulong d=HistoryDealGetTicket(i);
      if(d==0) continue;

      if((ulong)HistoryDealGetInteger(d,DEAL_POSITION_ID)!=positionIdentifier)
         continue;

      ENUM_DEAL_ENTRY ent=(ENUM_DEAL_ENTRY)HistoryDealGetInteger(d,DEAL_ENTRY);
      if(ent!=DEAL_ENTRY_OUT && ent!=DEAL_ENTRY_OUT_BY)
         continue;

      price=HistoryDealGetDouble(d,DEAL_PRICE);
      profit=HistoryDealGetDouble(d,DEAL_PROFIT)+HistoryDealGetDouble(d,DEAL_SWAP)+HistoryDealGetDouble(d,DEAL_COMMISSION);
      reason=(ENUM_DEAL_REASON)HistoryDealGetInteger(d,DEAL_REASON);
      return true;
   }
   return false;
}

//====================================================================
// PRICE LEVELS
//====================================================================

double LegEntryPrice(const SetupState &s,int leg)
{
   return NormalizePrice(s.anchor - s.dir*InpSpacing*(leg-1));
}

double HardSL(const SetupState &s)
{
   return NormalizePrice(s.anchor - s.dir*InpHardSLDistance);
}

double EffectiveHardSL(const SetupState &s)
{
   double dist=(s.p6RecoveryProtected ? InpP6RecoverySLDistance : InpHardSLDistance);
   return NormalizePrice(s.anchor - s.dir*dist);
}

double BasketStop(const SetupState &s)
{
   double p2=(s.entryPrice[1]>0.0 ? s.entryPrice[1] : LegEntryPrice(s,2));
   return NormalizePrice(p2 + s.dir*InpBasketOffset);
}

// v10.4.3 TRUE RATCHET STAIRCASE TRAIL
// TP3/+20 => SL +5.
// +30 => SL +10, +40 => +15, +50 => +20, etc.
// tp3TrailStep can ONLY increase. Retraces never lower the stored stop step.
int CurrentTP3TrailStep(const SetupState &s)
{
   if(!s.tp3)
      return -1;

   MqlTick tick;
   if(!SymbolInfoTick(_Symbol,tick))
      return s.tp3TrailStep;

   double market=(s.dir==1 ? tick.bid : tick.ask);
   double favorable=s.dir*(market-s.anchor);

   // TP3 itself activates step 0 (+5 locked).
   int step=0;
   if(favorable>=30.0)
      step=1+(int)MathFloor((favorable-30.0+1e-9)/10.0);

   return step;
}

double TP3LatchedTrailSL(const SetupState &s)
{
   if(!s.tp3)
      return 0.0;

   int step=s.tp3TrailStep;
   if(step<0) step=0;

   double lockedProfit=5.0 + 5.0*step;
   return NormalizePrice(s.anchor + s.dir*lockedProfit);
}

int TargetSlotForLeg(const SetupState &s,int leg)
{
   int slot=leg;
   for(int p=0;p<leg-1;p++)
      if(s.deepProtectionExit[p])
         slot--;
   return MathMax(1,slot);
}

double TargetDistanceForSlot(const SetupState &s,int slot)
{
   if(slot==1)
      return (s.maxFilled>=2 ? 5.0 : 10.0);
   if(slot==2)
      return 10.0;
   if(slot==3)
      return 20.0;
   if(slot==4)
      return 25.0;
   if(slot==5)
      return (s.tp4 ? 50.0 : (s.tp3 ? 45.0 : 40.0));
   return (s.tp5 ? 75.0 : (s.tp4 ? 70.0 : (s.tp3 ? 65.0 : 60.0)));
}

double TargetPrice(const SetupState &s,int leg)
{
   int slot=TargetSlotForLeg(s,leg);
   double dist=TargetDistanceForSlot(s,slot);
   return NormalizePrice(s.anchor + s.dir*dist);
}

//====================================================================
// ORDER PLACEMENT
//====================================================================

bool PlaceLimit(int dir,double lot,double price,string comment)
{
   lot=NormalizeVolume(lot);
   price=NormalizePrice(price);

   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpDeviationPoints);

   bool ok=false;

   if(dir==1)
      ok=trade.BuyLimit(lot,price,_Symbol,0.0,0.0,ORDER_TIME_GTC,0,comment);
   else
      ok=trade.SellLimit(lot,price,_Symbol,0.0,0.0,ORDER_TIME_GTC,0,comment);

   if(!ok)
      Log("PlaceLimit failed "+comment+" ret="+IntegerToString((int)trade.ResultRetcode()));

   return ok;
}

bool ModifyPendingPrice(ulong ticket,double newPrice)
{
   if(ticket==0 || !OrderSelect(ticket))
      return false;

   double sl=OrderGetDouble(ORDER_SL);
   double tp=OrderGetDouble(ORDER_TP);
   ENUM_ORDER_TYPE_TIME tt=(ENUM_ORDER_TYPE_TIME)OrderGetInteger(ORDER_TYPE_TIME);
   datetime exp=(datetime)OrderGetInteger(ORDER_TIME_EXPIRATION);

   newPrice=NormalizePrice(newPrice);

   return trade.OrderModify(ticket,newPrice,sl,tp,tt,exp,0.0);
}

bool ModifyPosition(ulong ticket,double sl,double tp)
{
   if(ticket==0 || !PositionSelectByTicket(ticket))
      return false;

   sl=NormalizePrice(sl);
   tp=NormalizePrice(tp);

   // Skip the request entirely when the position already has these exact
   // values; otherwise every tick re-sends an identical modify and the
   // broker rejects it as TRADE_RETCODE_NO_CHANGES (10025), spamming the log.
   double curSL=PositionGetDouble(POSITION_SL);
   double curTP=PositionGetDouble(POSITION_TP);
   if(MathAbs(curSL-sl)<1e-8 && MathAbs(curTP-tp)<1e-8)
      return true;

   bool ok=trade.PositionModify(ticket,sl,tp);
   if(!ok && trade.ResultRetcode()!=TRADE_RETCODE_NO_CHANGES)
      Log("PositionModify failed ticket="+IntegerToString((int)ticket)+" ret="+IntegerToString((int)trade.ResultRetcode()));
   return ok;
}

void PlaceScaleOrders(int idx)
{
   if(idx<0 || idx>=ArraySize(setups)) return;

   SetupState s=setups[idx];

   if(!s.canScale || s.tp1 || InNewsWindow(TimeCurrent()))
      return;

   for(int leg=2;leg<=6;leg++)
   {
      int p=leg-1;

      if(s.everFilled[p])
         continue;

      string c=EntryComment(s.id,leg);

      ulong ot=0;
      if(FindPendingOrderByComment(c,ot))
         continue;

      double ep=LegEntryPrice(s,leg);
      PlaceLimit(s.dir,s.lot,ep,c);
   }
}

void CancelUnfilledScaleOrders(int idx)
{
   if(idx<0 || idx>=ArraySize(setups)) return;

   for(int leg=2;leg<=6;leg++)
   {
      int p=leg-1;
      if(!setups[idx].everFilled[p])
         CancelOrderByComment(EntryComment(setups[idx].id,leg));
   }
}


//====================================================================
// DYNAMIC LOT REFRESH AFTER EACH REALISED TP
//====================================================================
// MT5 cannot change the volume of an existing pending order in-place.
// Therefore a pending order whose desired volume changed is cancelled and
// immediately re-created at the SAME entry price, with the SAME setup/leg
// comment and the freshly calculated equity-based lot size.
// Already-filled positions are never resized.
bool ReplacePendingVolume(string comment,double newLot)
{
   ulong ticket=0;
   if(!FindPendingOrderByComment(comment,ticket))
      return false;

   if(!OrderSelect(ticket))
      return false;

   ENUM_ORDER_TYPE type=(ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
   if(type!=ORDER_TYPE_BUY_LIMIT && type!=ORDER_TYPE_SELL_LIMIT)
      return false;

   double oldLot=OrderGetDouble(ORDER_VOLUME_CURRENT);
   double price=OrderGetDouble(ORDER_PRICE_OPEN);
   newLot=NormalizeVolume(newLot);

   double step=SymbolInfoDouble(_Symbol,SYMBOL_VOLUME_STEP);
   double tol=(step>0.0 ? step/2.0 : 0.0000001);
   if(MathAbs(oldLot-newLot)<tol)
      return false;

   int dir=(type==ORDER_TYPE_BUY_LIMIT ? 1 : -1);

   if(!trade.OrderDelete(ticket))
   {
      Log("LOT REFRESH delete failed "+comment+" ret="+IntegerToString((int)trade.ResultRetcode()));
      return false;
   }

   if(!PlaceLimit(dir,newLot,price,comment))
   {
      Log("LOT REFRESH re-place failed "+comment+" @ "+DoubleToString(price,_Digits));
      return false;
   }

   Log("LOT REFRESH "+comment+" "+DoubleToString(oldLot,2)+" -> "+DoubleToString(newLot,2));
   return true;
}

void RefreshAllPendingLotsAfterTP(string reason)
{
   double newLot=CalcLots();
   int changed=0;

   // Armed P1 may belong to a setup that has not filled yet.
   if(g_pendingP1)
   {
      string c=EntryComment(g_pendingSetupID,1);
      if(ReplacePendingVolume(c,newLot))
         changed++;
      g_pendingLot=newLot;
      ulong t=0;
      if(FindPendingOrderByComment(c,t))
         g_pendingP1Ticket=t;
   }

   // Update the stored lot for every still-live setup. This affects any
   // future re-issued/unfilled scale limits. Existing positions keep volume.
   for(int i=0;i<ArraySize(setups);i++)
   {
      if(!setups[i].used)
         continue;

      setups[i].lot=newLot;

      for(int leg=2;leg<=6;leg++)
      {
         int p=leg-1;
         if(setups[i].everFilled[p])
            continue;

         string c=EntryComment(setups[i].id,leg);
         if(ReplacePendingVolume(c,newLot))
            changed++;
      }
   }

   g_debugLastAction="LOT UPDATE AFTER "+reason+" => "+DoubleToString(newLot,2)+
                " ("+IntegerToString(changed)+" pending changed)";
   Log(g_debugLastAction);
}

//====================================================================
// P1 PENDING MANAGEMENT
//====================================================================

void ClearPendingP1(bool cancelOrder)
{
   if(cancelOrder && g_pendingP1)
      CancelOrderByComment(EntryComment(g_pendingSetupID,1));

   g_pendingP1=false;
   g_pendingSetupID=0;
   g_pendingDir=0;
   g_pendingLot=0.0;
   g_pendingP1Ticket=0;
}

void ArmNewP1(int dir)
{
   // Never reserve a fresh setup while an orphaned EA limit still exists.
   CleanupStalePendingOrders("before new P1");

   if(!InpAllowNewSetups)
      return;

   if(g_pendingP1)
      return;

   datetime bar=iTime(_Symbol,InpTimeframe,0);
   if(bar==g_lastArmBar)
      return;

   double ep=0.0;
   if(!GetCurrentPendingEMA(dir,ep))
      return;

   int sid=g_nextSetupID++;
   double lot=CalcLots();
   string c=EntryComment(sid,1);

   if(PlaceLimit(dir,lot,ep,c))
   {
      g_pendingP1=true;
      g_pendingSetupID=sid;
      g_pendingDir=dir;
      g_pendingLot=lot;
      g_lastArmBar=bar;

      ulong ot=0;
      if(FindPendingOrderByComment(c,ot))
         g_pendingP1Ticket=ot;

      Log("Armed "+c+" at EMA "+DoubleToString(ep,_Digits));
   }
}

void RefreshPendingP1Price()
{
   if(!g_pendingP1)
      return;

   double ep=0.0;
   if(!GetCurrentPendingEMA(g_pendingDir,ep))
      return;

   ulong ot=0;
   if(FindPendingOrderByComment(EntryComment(g_pendingSetupID,1),ot))
   {
      double old=OrderGetDouble(ORDER_PRICE_OPEN);
      if(MathAbs(old-ep) > SymbolInfoDouble(_Symbol,SYMBOL_POINT)*0.5)
         ModifyPendingPrice(ot,ep);
   }
}

//====================================================================
// SCAN POSITIONS AND DETECT FILLS / EXITS
//====================================================================

void RegisterPendingP1FillIfNeeded()
{
   if(!g_pendingP1)
      return;

   string c=EntryComment(g_pendingSetupID,1);

   ulong pt=0,pid=0;
   double ep=0.0,vol=0.0;

   if(FindOpenPositionByComment(c,pt,pid,ep,vol))
   {
      if(FindSetupIndex(g_pendingSetupID)<0)
      {
         int idx=CreateSetup(g_pendingSetupID,g_pendingDir,ep,g_pendingLot);
         if(idx>=0)
         {
            setups[idx].wasOpen[0]=true;
            setups[idx].positionTicket[0]=pt;
            setups[idx].positionIdentifier[0]=pid;
            setups[idx].entryPrice[0]=ep;
            PlaceScaleOrders(idx);
         }
      }

      ClearPendingP1(false);
      g_reloadArmed=false;
      g_reloadWaitConfirm=false;
      g_reloadDir=0;
   }
}

void UpdateOpenStateForSetup(int idx)
{
   if(idx<0 || idx>=ArraySize(setups))
      return;

   SetupState s=setups[idx];
   bool tpEvent=false;
   string tpEventName="";

   for(int leg=1;leg<=6;leg++)
   {
      int p=leg-1;
      string c=EntryComment(s.id,leg);

      ulong pt=0,pid=0;
      double ep=0.0,vol=0.0;
      bool isOpen=FindOpenPositionByComment(c,pt,pid,ep,vol);

      if(isOpen)
      {
         if(!s.everFilled[p])
         {
            s.everFilled[p]=true;
            s.entryPrice[p]=ep;
            s.maxFilled=MathMax(s.maxFilled,leg);
            Log(c+" filled @ "+DoubleToString(ep,_Digits));

            // Once P2 fills, P1 target permanently becomes +5 for this setup.
            // ManagePositions() will immediately update P1.
         }

         s.wasOpen[p]=true;
         s.positionTicket[p]=pt;
         s.positionIdentifier[p]=pid;
         s.entryPrice[p]=ep;
      }
      else
      {
         if(s.wasOpen[p] && s.everFilled[p])
         {
            double xp=0.0,pnl=0.0;
            ENUM_DEAL_REASON reason=DEAL_REASON_CLIENT;

            if(GetLastExitForPosition(s.positionIdentifier[p],xp,pnl,reason))
            {
               s.lastExitPrice[p]=xp;
               s.lastExitProfit[p]=pnl;

               double tol=MathMax(SymbolInfoDouble(_Symbol,SYMBOL_POINT)*5.0,0.05);

               // Versie 07: classify a deep-protection BE+1 exit BEFORE TP detection.
               // This prevents a profitable P1 BE+1 stop from being mistaken for TP1.
               bool protectionExit=false;
               if(s.deepProtectionActive && !s.tp1)
               {
                  double prot=NormalizePrice(s.entryPrice[p] + s.dir*1.0);
                  bool nearProtection=(MathAbs(xp-prot)<=MathMax(tol,0.15));
                  if(nearProtection)
                  {
                     s.deepProtectionExit[p]=true;
                     protectionExit=true;
                     Log("DEEP BE+1 exit S"+IntegerToString(s.id)+" P"+IntegerToString(leg));
                  }
               }

               if(!protectionExit)
               {
                  int slot=TargetSlotForLeg(s,leg);
                  double target=TargetPrice(s,leg);
                  bool hitTarget=(s.dir==1 ? xp>=target-tol : xp<=target+tol);

                  if(hitTarget)
                  {
                     if(slot==1 && !s.tp1)
                     {
                        s.tp1=true;
                        s.canScale=false;
                        CancelUnfilledScaleOrders(idx);
                        tpEvent=true; tpEventName="TP1 S"+IntegerToString(s.id);
                        Log("TP1 detected S"+IntegerToString(s.id)+" by P"+IntegerToString(leg));
                     }
                     else if(slot==2 && !s.tp2)
                     {
                        s.tp2=true;
                        tpEvent=true; tpEventName="TP2 S"+IntegerToString(s.id);
                        Log("TP2 detected S"+IntegerToString(s.id)+" by P"+IntegerToString(leg));
                     }
                     else if(slot==3 && !s.tp3)
                     {
                        s.tp3=true;
                        tpEvent=true; tpEventName="TP3 S"+IntegerToString(s.id);
                     }
                     else if(slot==4 && !s.tp4)
                     {
                        s.tp4=true;
                        tpEvent=true; tpEventName="TP4 S"+IntegerToString(s.id);
                     }
                     else if(slot==5 && !s.tp5)
                     {
                        s.tp5=true;
                        tpEvent=true; tpEventName="TP5 S"+IntegerToString(s.id);
                     }
                  }

                  // Existing basket-recovery detection remains tied to the actual P2
                  // only when P2 still owns TP2 (i.e. no earlier protective promotion).
                  if(leg==2 && !s.tp2 && !s.deepProtectionExit[0] && s.tp1 && !s.basketRecovery)
                  {
                     double bs=BasketStop(s);
                     bool hitBasket=(s.dir==1 ? xp<=bs+tol : xp>=bs-tol);
                     if(hitBasket)
                     {
                        s.basketRecovery=true;
                        Log("Basket recovery detected S"+IntegerToString(s.id));
                     }
                  }
               }

               // Hard SL detection: negative exit at/beyond setup hard SL
               if(!s.switched && pnl<0.0)
               {
                  double hsl=HardSL(s);
                  bool hitHSL=(s.dir==1 ? xp<=hsl+tol : xp>=hsl-tol);

                  if(hitHSL)
                  {
                     s.switched=true;
                     s.canScale=false;
                     g_biasOverride=-s.dir;
                     g_recoveryDir=g_biasOverride;
                     g_recoveryFromSetup=s.id;
                     g_cooldownUntil=TimeCurrent()+InpCooldownMinutes*60;

                     CancelUnfilledScaleOrders(idx);
                     ClearPendingP1(true);
                     g_reloadWaitConfirm=false;
                     g_reloadArmed=false;
                     g_reloadDir=0;

                     Log("HARD SL S"+IntegerToString(s.id)+" => RECOVERY LOCK "+(g_recoveryDir==1?"BUY":"SELL")+" after cooldown");
                  }
               }
            }

            s.wasOpen[p]=false;
            s.positionTicket[p]=0;
         }
      }
   }

   // v10.2 P6 -> P3 recovery protection.
   // Conservative sequencing: P6 must have filled first, and the recovery to P3
   // must happen on a LATER M15 bar. A same-bar touch is intentionally ignored.
   if(s.maxFilled>=6)
   {
      datetime currentBar=iTime(_Symbol,InpTimeframe,0);

      if(s.p6FillBar==0)
         s.p6FillBar=currentBar;

      if(!s.p6RecoveryProtected && currentBar>s.p6FillBar)
      {
         MqlRates r[1];
         if(CopyRates(_Symbol,InpTimeframe,0,1,r)==1)
         {
            double p3=LegEntryPrice(s,3);
            bool recovered=(s.dir==1 ? r[0].high>=p3 : r[0].low<=p3);

            if(recovered)
            {
               s.p6RecoveryProtected=true;
               Log("P6->P3 recovery S"+IntegerToString(s.id)+
                   " => hard SL tightens to P1 +/-"+
                   DoubleToString(InpP6RecoverySLDistance,1));
            }
         }
      }
   }

   // MQL5 does not allow a local reference bound to an array element.
   // Persist the modified copy back into the setup array.
   setups[idx]=s;

   // Recalculate sizing immediately after every newly detected realised TP.
   // This updates pending orders only; filled positions retain their volume.
   if(tpEvent)
      RefreshAllPendingLotsAfterTP(tpEventName);
}

bool SetupHasAnyOpenFromLeg2(int idx)
{
   if(idx<0 || idx>=ArraySize(setups))
      return false;

   for(int p=1;p<MAX_LEGS;p++)
      if(setups[idx].wasOpen[p])
         return true;

   return false;
}

bool SetupHasAnyOpen(int idx)
{
   if(idx<0 || idx>=ArraySize(setups))
      return false;

   for(int p=0;p<MAX_LEGS;p++)
      if(setups[idx].wasOpen[p])
         return true;

   return false;
}

bool SetupHasAnyFilled(int idx)
{
   if(idx<0 || idx>=ArraySize(setups))
      return false;

   for(int p=0;p<MAX_LEGS;p++)
      if(setups[idx].everFilled[p])
         return true;

   return false;
}

//====================================================================
// BIAS SWITCH / BLOCKER / RELOAD
//====================================================================

void EvaluateHybridBasketSwitches()
{
   for(int i=0;i<ArraySize(setups);i++)
   {
      UpdateSafeLatch(i);
      SetupState s=setups[i];

      if(!s.used || s.switched)
         continue;

      // Versie 07: if a P5/P6 recovery was protected at BE+1 and every
      // remaining position is stopped before TP1, treat the setup as failed
      // and switch bias using the existing recovery-lock mechanism.
      if(s.deepProtectionActive && !s.tp1 && s.maxFilled>=5 && !SetupHasAnyOpen(i))
      {
         s.switched=true;
         s.canScale=false;
         g_biasOverride=-s.dir;
         g_recoveryDir=g_biasOverride;
         g_recoveryFromSetup=s.id;

         ClearPendingP1(true);
         g_reloadWaitConfirm=false;
         g_reloadArmed=false;
         g_reloadDir=0;

         Log("DEEP BE+1 SWITCH S"+IntegerToString(s.id)+" => RECOVERY LOCK "+(g_recoveryDir==1?"BUY":"SELL"));
      }

      if(s.basketRecovery && !s.tp2 && s.maxFilled>=InpSwitchMinFill)
      {
         if(!SetupHasAnyOpenFromLeg2(i))
         {
            s.switched=true;
            s.canScale=false;
            g_biasOverride=-s.dir;
            g_recoveryDir=g_biasOverride;
            g_recoveryFromSetup=s.id;

            ClearPendingP1(true);
            g_reloadWaitConfirm=false;
            g_reloadArmed=false;
            g_reloadDir=0;

            Log("BASKET SWITCH S"+IntegerToString(s.id)+" => RECOVERY LOCK "+(g_recoveryDir==1?"BUY":"SELL"));
         }
      }

      setups[i]=s;
   }
}

bool BlockerUnlocked()
{
   if(g_blockerSetupID==0)
      return true;

   int idx=FindSetupIndex(g_blockerSetupID);
   if(idx<0)
      return true;

   SetupState s=setups[idx];

   bool fullyClosed=SetupHasAnyFilled(idx) && !SetupHasAnyOpen(idx);

   return (s.tp2 || s.switched || fullyClosed);
}

void EvaluateReloadStart()
{
   if(g_blockerSetupID==0 || g_recoveryDir!=0 || InCooldown() || InNewsWindow(TimeCurrent()))
      return;

   int idx=FindSetupIndex(g_blockerSetupID);
   if(idx<0) return;

   SetupState s=setups[idx];

   if(s.tp2 && !s.reloadUsed)
   {
      bool biasOK=(g_biasOverride==0 || g_biasOverride==s.dir);
      if(biasOK)
      {
         g_reloadWaitConfirm=true;
         g_reloadArmed=false;
         g_reloadDir=s.dir;
         s.reloadUsed=true;
         Log("TP2 reload waiting confirmation S"+IntegerToString(s.id));
      }
   }

   setups[idx]=s;
}

void EvaluateReloadConfirmationOnNewBar()
{
   if(!g_reloadWaitConfirm || InCooldown() || InNewsWindow(TimeCurrent()))
      return;

   int pb=ClosedBarPB();

   bool confirm=(pb==g_reloadDir);
   bool invalid=(pb==-g_reloadDir);

   if(confirm)
   {
      g_reloadWaitConfirm=false;
      g_reloadArmed=true;
      Log("Reload confirmed; waiting EMA retest.");
   }
   else if(invalid)
   {
      g_reloadWaitConfirm=false;
      g_reloadArmed=false;
      g_reloadDir=0;
      // g_recoveryDir intentionally survives cooldown/news.
   }
}


//====================================================================
// SAFE SETUP STATE
//====================================================================
// SAFE means: if every currently open leg were stopped at its CURRENT live SL,
// the combined result of those open legs is >= break-even.
// It is a one-way latch: SAFE can never become UNSAFE again.
bool SetupGuaranteedSafe(const SetupState &s)
{
   bool anyOpen=false;
   double guaranteed=0.0;
   double tickSize=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_SIZE);
   double tickValue=SymbolInfoDouble(_Symbol,SYMBOL_TRADE_TICK_VALUE);
   if(tickSize<=0.0 || tickValue<=0.0)
      return false;

   for(int p=0;p<MAX_LEGS;p++)
   {
      ulong ticket=s.positionTicket[p];
      if(ticket==0 || !PositionSelectByTicket(ticket))
         continue;

      anyOpen=true;
      double sl=PositionGetDouble(POSITION_SL);
      if(sl<=0.0)
         return false;

      double openPrice=PositionGetDouble(POSITION_PRICE_OPEN);
      double volume=PositionGetDouble(POSITION_VOLUME);
      ENUM_POSITION_TYPE type=(ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE);
      double move=(type==POSITION_TYPE_BUY ? sl-openPrice : openPrice-sl);
      guaranteed += (move/tickSize)*tickValue*volume;
   }
   return anyOpen && guaranteed>=-0.01;
}

void UpdateSafeLatch(int idx)
{
   if(idx<0 || idx>=ArraySize(setups) || setups[idx].setupSafe)
      return;
   if(SetupGuaranteedSafe(setups[idx]))
   {
      SetupState s=setups[idx];
      s.setupSafe=true;
      setups[idx]=s;
      g_debugLastAction="SAFE LATCHED S"+IntegerToString(s.id);
      Log("SETUP SAFE S"+IntegerToString(s.id));
   }
}


//====================================================================
// v10.4.3 PASSIVE EXIT REPAIR
// Safety-only check. It touches ONLY live positions whose ticket is already
// known by the existing setup state. It never reconstructs/relinks setup state
// and never changes layering/pending/reload/recovery logic.
//====================================================================
void PassiveRepairKnownPositionExits()
{
   for(int i=0;i<ArraySize(setups);i++)
   {
      SetupState s=setups[i];
      if(!s.used)
         continue;

      for(int p=0;p<MAX_LEGS;p++)
      {
         ulong ticket=s.positionTicket[p];
         if(ticket==0 || !PositionSelectByTicket(ticket))
            continue;

         if(PositionGetString(POSITION_SYMBOL)!=_Symbol)
            continue;

         long magic=(long)PositionGetInteger(POSITION_MAGIC);
         if(magic!=(long)InpMagic)
            continue;

         int leg=p+1;
         double existingSL=PositionGetDouble(POSITION_SL);
         double existingTP=PositionGetDouble(POSITION_TP);

         // Do nothing when both exits already exist.
         if(existingSL>0.0 && existingTP>0.0)
            continue;

         // Recalculate exits from the setup's EXISTING state only.
         double sl=EffectiveHardSL(s);
         double tp=TargetPrice(s,leg);

         if(s.tp1 && leg>=2)
         {
            double basketSL=BasketStop(s);
            if(basketSL>0.0)
            {
               if(s.dir==1) sl=MathMax(sl,basketSL);
               else         sl=MathMin(sl,basketSL);
            }
         }

         // Profit ratchet remains the only post-TP3 tightening mechanism.
         if(s.tp3 && leg>=4)
         {
            double trailSL=TP3LatchedTrailSL(s);
            if(trailSL>0.0)
            {
               if(s.dir==1) sl=MathMax(sl,trailSL);
               else         sl=MathMin(sl,trailSL);
            }
         }

         // Preserve whichever valid exit already exists.
         double repairSL=(existingSL>0.0 ? existingSL : sl);
         double repairTP=(existingTP>0.0 ? existingTP : tp);

         // Never loosen an existing SL.
         if(existingSL>0.0)
            repairSL=existingSL;

         if(repairSL<=0.0 || repairTP<=0.0)
         {
            g_debugLastAction="PASSIVE REPAIR SKIP S"+IntegerToString(s.id)+"-P"+IntegerToString(leg);
            continue;
         }

         if(ModifyPosition(ticket,repairSL,repairTP))
         {
            g_debugLastAction="PASSIVE EXIT REPAIR S"+IntegerToString(s.id)+"-P"+IntegerToString(leg);
            Log(g_debugLastAction);
         }
         else
         {
            g_debugLastAction="PASSIVE REPAIR FAILED S"+IntegerToString(s.id)+"-P"+IntegerToString(leg);
            Log(g_debugLastAction);
         }
      }
   }
}


//====================================================================
// v10.4.3 HOURLY ZERO-EXIT SAFETY SCAN
// Independent failsafe. Once per hour it checks this EA's live XAUUSD positions.
// It ONLY fills fields that are 0.00:
//   - missing SL: set to individual position break-even if broker-valid now;
//   - missing TP: set 10.0 XAUUSD price points beyond the CURRENT live market.
// Existing non-zero SL/TP values are never changed by this scan.
// No setup state, layering, pending orders, recovery, reload, SAFE or news state is touched.
//====================================================================
void HourlyZeroExitSafetyScan()
{
   datetime now=TimeCurrent();
   if(g_lastHourlySafetyScan!=0 && (now-g_lastHourlySafetyScan)<3600)
      return;

   g_lastHourlySafetyScan=now;

   MqlTick tick;
   if(!SymbolInfoTick(_Symbol,tick))
      return;

   double point=SymbolInfoDouble(_Symbol,SYMBOL_POINT);
   int stopsLevel=(int)SymbolInfoInteger(_Symbol,SYMBOL_TRADE_STOPS_LEVEL);
   double minStopDistance=stopsLevel*point;

   int repaired=0;

   for(int n=PositionsTotal()-1;n>=0;n--)
   {
      ulong ticket=PositionGetTicket(n);
      if(ticket==0 || !PositionSelectByTicket(ticket))
         continue;

      if(PositionGetString(POSITION_SYMBOL)!=_Symbol)
         continue;

      long magic=(long)PositionGetInteger(POSITION_MAGIC);
      if(magic!=(long)InpMagic)
         continue;

      double oldSL=PositionGetDouble(POSITION_SL);
      double oldTP=PositionGetDouble(POSITION_TP);

      // Nothing missing: this safety scan must not touch the position.
      if(oldSL>0.0 && oldTP>0.0)
         continue;

      ENUM_POSITION_TYPE type=(ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE);
      double entry=PositionGetDouble(POSITION_PRICE_OPEN);
      double newSL=oldSL;
      double newTP=oldTP;

      // Fill missing TP only: 10 price points beyond CURRENT executable-side market.
      if(oldTP<=0.0)
      {
         if(type==POSITION_TYPE_BUY)
            newTP=NormalizePrice(tick.bid+10.0);
         else
            newTP=NormalizePrice(tick.ask-10.0);
      }

      // Fill missing SL only when individual BE is currently broker-valid.
      if(oldSL<=0.0)
      {
         bool beValid=false;
         if(type==POSITION_TYPE_BUY)
            beValid=(tick.bid>entry && (tick.bid-entry)>=minStopDistance);
         else
            beValid=(tick.ask<entry && (entry-tick.ask)>=minStopDistance);

         if(beValid)
            newSL=NormalizePrice(entry);
      }

      // If neither missing field could be made valid, retry next hourly scan.
      if(newSL==oldSL && newTP==oldTP)
         continue;

      if(ModifyPosition(ticket,newSL,newTP))
      {
         repaired++;
         g_debugLastAction="HOURLY SAFETY ticket "+IntegerToString((int)ticket)+
                           " SL="+DoubleToString(newSL,_Digits)+
                           " TP="+DoubleToString(newTP,_Digits);
         Log(g_debugLastAction);
      }
      else
      {
         g_debugLastAction="HOURLY SAFETY FAILED ticket "+IntegerToString((int)ticket);
         Log(g_debugLastAction);
      }
   }

   if(repaired==0)
      Log("HOURLY SAFETY SCAN: no zero-exit repair needed");
}


//====================================================================
// ONLY SL-TRAIL CHANGE - WORKING v10.4.3 BASE
//
// Reference for trailing OLDER same-direction setups:
// 1) If a NEW P1 limit is active, use its ACTUAL current limit price.
// 2) If that P1 has filled and the limit disappeared, use the anchor/P1
//    of the newest created setup.
//
// BUY  older setup SL = newest P1 - 10
// SELL older setup SL = newest P1 + 10
//
// No new state variables are introduced.
// No pending orders, layering, setup creation, recovery, bias, news,
// lot sizing or TP logic is changed.
//====================================================================
bool GetNewestP1TrailReference(int &refSetupID,int &refDir,double &refPrice)
{
   refSetupID=0;
   refDir=0;
   refPrice=0.0;

   // Active P1 limit has priority. Read its actual live order price so a moving
   // EMA limit is followed correctly without touching the pending-order logic.
   if(g_pendingP1 && g_pendingSetupID>0 && g_pendingDir!=0)
   {
      ulong ot=0;
      if(FindPendingOrderByComment(EntryComment(g_pendingSetupID,1),ot))
      {
         refSetupID=g_pendingSetupID;
         refDir=g_pendingDir;
         refPrice=OrderGetDouble(ORDER_PRICE_OPEN);
         return (refPrice>0.0);
      }
   }

   // No P1 limit present: retain the P1/anchor of the newest existing setup.
   for(int i=0;i<ArraySize(setups);i++)
   {
      SetupState s=setups[i];
      if(!s.used || s.id<=refSetupID || s.anchor<=0.0 || s.dir==0)
         continue;

      refSetupID=s.id;
      refDir=s.dir;
      refPrice=s.anchor;
   }

   return (refSetupID>0 && refDir!=0 && refPrice>0.0);
}

//====================================================================
// POSITION EXIT MANAGEMENT
//====================================================================

void ManagePositions()
{
   for(int i=0;i<ArraySize(setups);i++)
   {
      SetupState s=setups[i];

      if(!s.used || s.switched)
         continue;

      double hardSL=EffectiveHardSL(s);
      double basketSL=BasketStop(s);

      // Versie 07 deep-zone protection: P5 or P6 must have filled. Before TP1,
      // once executable-side market recovers 1 point beyond P1, latch protection.
      // Cancel any still-unfilled deeper scale order so no new risk is added after
      // the recovery protection has activated.
      if(!s.deepProtectionActive && !s.tp1 && s.maxFilled>=5)
      {
         MqlTick tick;
         if(SymbolInfoTick(_Symbol,tick))
         {
            double market=(s.dir==1 ? tick.bid : tick.ask);
            double trigger=s.anchor+s.dir*1.0;
            bool recovered=(s.dir==1 ? market>=trigger : market<=trigger);
            if(recovered)
            {
               s.deepProtectionActive=true;
               setups[i]=s;
               CancelUnfilledScaleOrders(i);
               Log("DEEP PROTECTION ACTIVE S"+IntegerToString(s.id)+" => open legs BE+1");
            }
         }
      }

      for(int leg=1;leg<=6;leg++)
      {
         int p=leg-1;

         if(!s.wasOpen[p] || s.positionTicket[p]==0)
            continue;

         double tp=TargetPrice(s,leg);
         double sl=hardSL;

         if(s.tp1 && TargetSlotForLeg(s,leg)>=2)
            sl=basketSL;

         // Before TP1, deep-zone recovery protection locks each still-open leg
         // at its own entry +/-1. ModifyPosition will keep retrying if a stop is
         // temporarily too close to the live market for the broker to accept.
         if(s.deepProtectionActive && !s.tp1)
         {
            double protSL=NormalizePrice(s.entryPrice[p] + s.dir*1.0);
            if(s.dir==1) sl=MathMax(sl,protSL);
            else         sl=MathMin(sl,protSL);
         }

         // ONLY SL-TRAIL CHANGE:
         // Older setups in the SAME direction trail 10 points behind the newest P1.
         // While the newest P1 is still a limit, use its live limit price.
         // After it fills/disappears, keep using that newest setup's P1 anchor.
         int newestP1SetupID=0;
         int newestP1Dir=0;
         double newestP1Price=0.0;
         if(GetNewestP1TrailReference(newestP1SetupID,newestP1Dir,newestP1Price))
         {
            if(s.id<newestP1SetupID && s.dir==newestP1Dir)
            {
               double followSL=NormalizePrice(newestP1Price - s.dir*10.0);

               // Never loosen an SL: only move protection in the profitable direction.
               if(s.dir==1)
                  sl=MathMax(sl,followSL);
               else
                  sl=MathMin(sl,followSL);
            }
         }

         // Extra safety: never loosen the SL already stored on the live position.
         if(PositionSelectByTicket(s.positionTicket[p]))
         {
            double existingSL=PositionGetDouble(POSITION_SL);
            if(existingSL>0.0)
            {
               if(s.dir==1)
                  sl=MathMax(sl,existingSL);
               else
                  sl=MathMin(sl,existingSL);
            }
         }

         ModifyPosition(s.positionTicket[p],sl,tp);
      }
   }
}

//====================================================================
// NEWS / COOLDOWN BEHAVIOUR
//====================================================================

// Return total floating P/L for the still-open legs of one setup.
// Profit + swap is used; execution slippage can make the final realised result
// differ slightly from the pre-close floating value.
double SetupFloatingPnL(int idx)
{
   if(idx<0 || idx>=ArraySize(setups))
      return 0.0;

   double total=0.0;
   for(int p=0;p<MAX_LEGS;p++)
   {
      ulong t=setups[idx].positionTicket[p];
      if(!setups[idx].wasOpen[p] || t==0)
         continue;

      if(PositionSelectByTicket(t))
      {
         total+=PositionGetDouble(POSITION_PROFIT);
         total+=PositionGetDouble(POSITION_SWAP);
      }
   }
   return total;
}

bool AnyStrategyPositionOpen()
{
   for(int i=PositionsTotal()-1;i>=0;i--)
   {
      ulong t=PositionGetTicket(i);
      if(t==0 || !PositionSelectByTicket(t)) continue;
      if(PositionGetString(POSITION_SYMBOL)!=_Symbol) continue;
      if((long)PositionGetInteger(POSITION_MAGIC)!=InpMagic) continue;
      return true;
   }
   return false;
}

void CloseSetupPositions(int idx,string reason)
{
   if(idx<0 || idx>=ArraySize(setups))
      return;

   // Close by ticket so a hedging account keeps P1-P6 independent.
   for(int p=0;p<MAX_LEGS;p++)
   {
      ulong t=setups[idx].positionTicket[p];
      if(!setups[idx].wasOpen[p] || t==0)
         continue;

      if(PositionSelectByTicket(t))
      {
         if(!trade.PositionClose(t,InpDeviationPoints))
            Log("News BE close failed ticket="+IntegerToString((int)t)+
                " ret="+IntegerToString((int)trade.ResultRetcode()));
      }
   }
   Log(reason+" S"+IntegerToString(setups[idx].id));
}

// Existing positions are not force-closed at a loss for news.
// During the blackout, each active setup is closed only once its combined
// floating P/L reaches the configured break-even threshold or better.
void ManageActiveSetupsForNews()
{
   if(!InpCloseBasketAtBEInNews || !InNewsWindow(TimeCurrent()))
      return;

   for(int i=0;i<ArraySize(setups);i++)
   {
      if(!setups[i].used || !SetupHasAnyOpen(i))
         continue;

      UpdateSafeLatch(i);
      if(setups[i].setupSafe)
         continue; // already guaranteed safe: leave it alone for TP/ratchet

      double pnl=SetupFloatingPnL(i);
      if(pnl>=InpNewsBasketBEProfit)
      {
         Log("NEWS basket BE reached S"+IntegerToString(setups[i].id)+
             " floating="+DoubleToString(pnl,2));
         CloseSetupPositions(i,"NEWS basket closed at/above BE");
      }
   }
}

// Find the most recent programmed news event whose +90m blackout has ended.
datetime MostRecentCompletedNewsEvent(datetime now)
{
   if(!InpUseNewsFilter) return 0;
   datetime best=0;
   int w=InpNewsWindowMinutes*60;
   for(int i=0;i<ArraySize(g_newsBelgium);i++)
   {
      datetime serverEvent=BelgiumToServer(g_newsBelgium[i]);
      if(now>=serverEvent+w && serverEvent>best)
         best=serverEvent;
   }
   return best;
}

// CENTRAL HARD RESET. This deliberately clears every directional/setup gate that
// can survive a news blackout. It is only executed when the strategy is flat.
void HardPostNewsStateReset(datetime eventTime)
{
   ClearPendingP1(true);
   g_blockerSetupID=0;
   g_biasOverride=BIAS_AUTO;
   g_recoveryDir=0;
   g_recoveryFromSetup=0;
   g_reloadWaitConfirm=false;
   g_reloadArmed=false;
   g_reloadDir=0;
   g_pendingP1Ticket=0;
   g_lastArmBar=0; // allow a fresh arm immediately after the reset
   g_postNewsResetPending=false;
   g_lastPostNewsResetEvent=eventTime;

   CleanupStalePendingOrders("hard post-news reset");

   int pb=ClosedBarPB();
   g_debugLastAction="HARD POST-NEWS RESET -> "+(pb==1?"BUY":(pb==-1?"SELL":"NEUTRAL"));
   Log(g_debugLastAction);
}

// Robust post-news reset: it does not depend only on seeing the exact transition
// tick. Once the latest programmed event is >90m old, the reset remains pending
// until the strategy is flat, then it fires exactly once for that event.
void UpdateNewsTransitionState()
{
   datetime now=TimeCurrent();
   bool news=InNewsWindow(now);
   datetime completed=MostRecentCompletedNewsEvent(now);

   if(completed>g_lastPostNewsResetEvent)
      g_postNewsResetPending=true;

   if(g_postNewsResetPending && !news && !AnyStrategyPositionOpen())
      HardPostNewsStateReset(completed);

   g_wasInNewsWindow=news;
}

void UpdateStateDebug()
{
   if(!InpShowStateDebug)
   {
      Comment("");
      return;
   }

   int pb=ClosedBarPB();
   string pbTxt=(pb==1?"GREEN / BUY":(pb==-1?"RED / SELL":"NEUTRAL"));
   string state="NORMAL";
   if(InNewsWindow(TimeCurrent())) state="NEWS BLOCK";
   else if(InCooldown()) state="COOLDOWN";
   else if(g_recoveryDir!=0) state="RECOVERY "+(g_recoveryDir==1?"BUY":"SELL");
   else if(g_reloadWaitConfirm) state="TP2 RELOAD WAIT CONFIRM";
   else if(g_reloadArmed) state="TP2 RELOAD ARMED";
   else if(g_pendingP1) state="P1 PENDING "+string(g_pendingDir==1?"BUY":"SELL");
   else if(g_postNewsResetPending) state="POST-NEWS RESET PENDING";

   string blocker=(g_blockerSetupID==0?"NONE":IntegerToString(g_blockerSetupID));
   string recovery=(g_recoveryDir==0?"NONE":(g_recoveryDir==1?"BUY":"SELL"));
   string reload=(g_reloadDir==0?"NONE":(g_reloadDir==1?"BUY":"SELL"));

   Comment("PB-EMA v10.3.7 DEBUG\n",
           "STATE: ",state,"\n",
           "PB: ",pbTxt,"\n",
           "BLOCKER: ",blocker," | unlocked=",(BlockerUnlocked()?"YES":"NO"),"\n",
           "RECOVERY: ",recovery," | RELOAD: ",reload,"\n",
           "PENDING P1: ",(g_pendingP1?"YES":"NO")," | POST-NEWS RESET: ",(g_postNewsResetPending?"PENDING":"DONE/IDLE"),"\n",
           "DESIRED LOT NOW: ",DoubleToString(CalcLots(),2),"\n",
           "LAST ACTION: ",g_debugLastAction);
}

void EnforceEntryBlocks()
{
   bool news=InNewsWindow(TimeCurrent());
   bool cool=InCooldown();

   if(news || cool)
   {
      if(g_pendingP1)
         ClearPendingP1(true);

      // If a TP2 reload is interrupted by news, allow it to restart after news.
      if(news && g_blockerSetupID!=0)
      {
         int idx=FindSetupIndex(g_blockerSetupID);
         if(idx>=0 && setups[idx].tp2)
            setups[idx].reloadUsed=false;
      }

      g_reloadWaitConfirm=false;
      g_reloadArmed=false;
      g_reloadDir=0;
   }

   if(news)
   {
      for(int i=0;i<ArraySize(setups);i++)
         CancelUnfilledScaleOrders(i);
   }
}

//====================================================================
// NEW-BAR LOGIC
//====================================================================

void HandleNewM15Bar()
{
   datetime bar=iTime(_Symbol,InpTimeframe,0);
   if(bar==0 || bar==g_lastM15Bar)
      return;

   g_lastM15Bar=bar;

   // Refresh a previously armed EMA limit to the newest closed-bar EMA.
   RefreshPendingP1Price();

   // Market-gap revalidation.
   datetime prev=iTime(_Symbol,InpTimeframe,1);
   if(prev>0 && (bar-prev)>=60*60)
   {
      double top,bot,c;
      if(GetClosedBarEMA(top,bot,c))
      {
         double op=iOpen(_Symbol,InpTimeframe,0);
         int gapBias=(op>top ? 1 : (op<bot ? -1 : 0));

         if(g_pendingP1 && gapBias!=g_pendingDir)
            ClearPendingP1(true);

         if(g_reloadArmed && gapBias!=g_reloadDir)
         {
            g_reloadArmed=false;
            g_reloadDir=0;
         }

         if(g_reloadWaitConfirm && gapBias!=g_reloadDir)
         {
            g_reloadWaitConfirm=false;
            g_reloadDir=0;
         }
      }
   }

   // Opposite PB invalidates an armed P1. Neutral does not.
   if(g_pendingP1)
   {
      int pb=ClosedBarPB();
      if(pb==-g_pendingDir)
         ClearPendingP1(true);
   }

   EvaluateReloadConfirmationOnNewBar();

   if(InNewsWindow(TimeCurrent()) || InCooldown())
      return;

   // RECOVERY HAS HIGHEST PRIORITY after a valid switch.
   // The lock survives cooldown, neutral PB and news blocking.
   // We wait until PB confirms the switched direction, then arm the EMA retest.
   // The lock is consumed only when that recovery P1 is successfully armed.
   if(g_recoveryDir!=0)
   {
      if(g_pendingP1)
         return;

      int recoveryPB=ClosedBarPB();
      if(recoveryPB==g_recoveryDir)
      {
         int d=g_recoveryDir;
         ArmNewP1(d);
         if(g_pendingP1)
         {
            Log("RECOVERY ARMED from S"+IntegerToString(g_recoveryFromSetup)+
                " => "+(d==1?"BUY":"SELL")+" EMA retest");
            g_recoveryDir=0;
            g_recoveryFromSetup=0;
         }
         return;
      }

      // Neutral or the old PB side does NOT cancel/flip the recovery lock.
      return;
   }

   // A normal/reload entry still respects the existing blocker.
   // Recovery is checked first so a valid hard-SL recovery cannot be hidden
   // behind an older blocker state.
   if(!BlockerUnlocked())
      return;

   // TP2 reload has priority only when no recovery lock is active.
   if(g_reloadArmed && !g_pendingP1)
   {
      bool biasOK=(g_biasOverride==0 || g_biasOverride==g_reloadDir);

      if(biasOK)
      {
         int d=g_reloadDir;
         g_reloadArmed=false;
         ArmNewP1(d);
         return;
      }
   }

   if(g_pendingP1 || g_reloadWaitConfirm || g_reloadArmed)
      return;

   int pb=ClosedBarPB();
   int wanted=(g_biasOverride!=0 ? g_biasOverride : pb);

   // If every higher-priority state is already clear but an old directional
   // override is the ONLY reason no P1 can be armed, release that stale lock.
   // This reuses the existing normal PB -> ArmNewP1 path; no second entry
   // engine, timer or watchdog state is introduced. Neutral PB remains idle.
   if(pb!=0 && g_biasOverride!=0 && g_biasOverride!=pb)
   {
      Log("ENTRY FLOW: stale bias override released => "+(pb==1 ? "BUY" : "SELL"));
      g_biasOverride=BIAS_AUTO;
      wanted=pb;
   }

   if(wanted==1 && pb==1)
      ArmNewP1(1);
   else if(wanted==-1 && pb==-1)
      ArmNewP1(-1);
}

//====================================================================
// VERSIE 09 - GENERAL 30-MINUTE WATCHDOG
//
// Purpose:
// 1) Every 30 minutes, make sure there is at most ONE purely-pending setup.
//    A setup that already has a live filled position is ACTIVE and is never
//    touched by this duplicate-pending cleanup; its remaining P2-P6 orders
//    stay under the normal strategy management.
// 2) If there is no pending setup at all and the normal entry state is fully
//    unlocked, restore a missing P1 in the current closed-bar PB direction.
//
// This watchdog never closes positions, never changes SL/TP, never creates
// P2-P6 itself and never calls MaintainScaleOrders(). It only removes duplicate
// purely-pending setup orders and can use the existing ArmNewP1() path when
// there is genuinely no pending setup left.
//====================================================================

// VERSIE 09 6M watchdog fix: use actual live broker/tester positions as truth.
// This avoids stale cached wasOpen[] flags after news from protecting an old
// purely-pending setup from duplicate cleanup.
bool WatchdogSetupHasLivePosition(int sid)
{
   for(int i=PositionsTotal()-1;i>=0;i--)
   {
      ulong ticket=PositionGetTicket(i);
      if(ticket==0 || !PositionSelectByTicket(ticket)) continue;
      if(PositionGetString(POSITION_SYMBOL)!=_Symbol) continue;
      if((long)PositionGetInteger(POSITION_MAGIC)!=InpMagic) continue;

      int psid=0,pleg=0;
      if(!ParseEntryComment(PositionGetString(POSITION_COMMENT),psid,pleg)) continue;
      if(psid==sid) return true;
   }
   return false;
}

void GeneralWatchdog30m()
{
   datetime now=TimeCurrent();
   datetime bucket=(datetime)((long)now/(30*60)*(30*60));
   if(bucket==g_lastGeneralWatchdog30)
      return;
   g_lastGeneralWatchdog30=bucket;

   // Never interfere with intentional entry blocks.
   if(InNewsWindow(now) || InCooldown())
      return;

   // First repair an internal P1 flag that no longer has a real order.
   if(g_pendingP1)
   {
      ulong pt=0;
      if(!FindPendingOrderByComment(EntryComment(g_pendingSetupID,1),pt))
         ClearPendingP1(false);
   }

   // Find the newest setup ID that currently owns at least one EA pending limit
   // AND has no live filled position. These are the only setups considered
   // "purely pending" by this watchdog.
   int newestPendingOnlySID=0;
   for(int i=OrdersTotal()-1;i>=0;i--)
   {
      ulong ticket=OrderGetTicket(i);
      if(ticket==0) continue;
      if(OrderGetString(ORDER_SYMBOL)!=_Symbol) continue;
      if((long)OrderGetInteger(ORDER_MAGIC)!=InpMagic) continue;

      ENUM_ORDER_STATE st=(ENUM_ORDER_STATE)OrderGetInteger(ORDER_STATE);
      if(st!=ORDER_STATE_PLACED && st!=ORDER_STATE_PARTIAL) continue;

      ENUM_ORDER_TYPE typ=(ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
      if(typ!=ORDER_TYPE_BUY_LIMIT && typ!=ORDER_TYPE_SELL_LIMIT) continue;

      int sid=0,leg=0;
      if(!ParseEntryComment(OrderGetString(ORDER_COMMENT),sid,leg)) continue;

      int idx=FindSetupIndex(sid);
      bool active=WatchdogSetupHasLivePosition(sid);
      if(!active && sid>newestPendingOnlySID)
         newestPendingOnlySID=sid;
   }

   // Delete every older purely-pending setup. Active setups are protected.
   int removed=0;
   if(newestPendingOnlySID>0)
   {
      for(int i=OrdersTotal()-1;i>=0;i--)
      {
         ulong ticket=OrderGetTicket(i);
         if(ticket==0) continue;
         if(OrderGetString(ORDER_SYMBOL)!=_Symbol) continue;
         if((long)OrderGetInteger(ORDER_MAGIC)!=InpMagic) continue;

         ENUM_ORDER_STATE st=(ENUM_ORDER_STATE)OrderGetInteger(ORDER_STATE);
         if(st!=ORDER_STATE_PLACED && st!=ORDER_STATE_PARTIAL) continue;

         ENUM_ORDER_TYPE typ=(ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
         if(typ!=ORDER_TYPE_BUY_LIMIT && typ!=ORDER_TYPE_SELL_LIMIT) continue;

         string c=OrderGetString(ORDER_COMMENT);
         int sid=0,leg=0;
         if(!ParseEntryComment(c,sid,leg)) continue;
         if(sid==newestPendingOnlySID) continue;

         int idx=FindSetupIndex(sid);
         if(WatchdogSetupHasLivePosition(sid))
            continue; // ACTIVE setup: never touch its remaining scale orders.

         if(trade.OrderDelete(ticket))
         {
            removed++;
            Log("WATCHDOG30 DUPLICATE PENDING REMOVED "+c+
                " keep S"+IntegerToString(newestPendingOnlySID));
         }
      }
   }

   // Synchronise the global P1 state if its setup was removed above.
   if(g_pendingP1 && g_pendingSetupID!=newestPendingOnlySID)
   {
      ulong pt=0;
      if(!FindPendingOrderByComment(EntryComment(g_pendingSetupID,1),pt))
         ClearPendingP1(false);
   }

   if(removed>0)
   {
      g_debugLastAction="WATCHDOG30 kept pending S"+IntegerToString(newestPendingOnlySID)+
                        ", removed "+IntegerToString(removed)+" duplicate order(s)";
      Log(g_debugLastAction);
   }

   // If one purely-pending setup remains, the pending side is healthy.
   if(newestPendingOnlySID>0)
      return;

   // Missing-entry recovery: use only the EXISTING normal P1 creation path.
   if(!InpAllowNewSetups || !BlockerUnlocked())
      return;
   if(g_recoveryDir!=0 || g_reloadWaitConfirm || g_reloadArmed)
      return;

   int pb=ClosedBarPB();
   if(pb==0)
      return;

   if(g_biasOverride!=BIAS_AUTO && g_biasOverride!=pb)
   {
      Log("WATCHDOG30 stale bias override cleared; PB="+(pb==1?"BUY":"SELL"));
      g_biasOverride=BIAS_AUTO;
   }

   int wanted=(g_biasOverride!=BIAS_AUTO ? g_biasOverride : pb);
   if(wanted!=pb)
      return;

   // ArmNewP1 normally blocks a second arm on the same M15 bar via g_lastArmBar.
   // For a 30-minute recovery check we explicitly release only that stale arm
   // timestamp; all other normal ArmNewP1 validations remain intact.
   g_lastArmBar=0;
   ArmNewP1(pb);

   if(g_pendingP1)
   {
      ulong pt=0;
      if(FindPendingOrderByComment(EntryComment(g_pendingSetupID,1),pt))
      {
         g_debugLastAction="WATCHDOG30 RESTORED P1 "+string(pb==1?"BUY":"SELL")+
                           " S"+IntegerToString(g_pendingSetupID);
         Log(g_debugLastAction);
      }
      else
         ClearPendingP1(false);
   }
}

//====================================================================
// PERIODIC SCALE-ORDER SAFETY
//====================================================================

void MaintainScaleOrders()
{
   if(InNewsWindow(TimeCurrent()))
      return;

   for(int i=0;i<ArraySize(setups);i++)
   {
      SetupState s=setups[i];

      if(!s.used || !s.canScale || s.tp1 || s.switched)
         continue;

      bool biasOK=(g_biasOverride==0 || g_biasOverride==s.dir);
      if(!biasOK)
         continue;

      PlaceScaleOrders(i);
   }
}

//====================================================================
// INITIALISATION
//====================================================================

int OnInit()
{
   trade.SetExpertMagicNumber(InpMagic);
   trade.SetDeviationInPoints(InpDeviationPoints);
   trade.SetAsyncMode(false);

   if(_Period!=InpTimeframe)
      Log("Warning: attach/test this EA on the configured timeframe, normally M15.");

   if(!IsHedgingAccount())
      Print("[PBEMA] WARNING: This strategy is designed for an MT5 HEDGING account. On a NETTING account P1-P6 cannot remain separate positions.");

   g_emaHighHandle=iMA(_Symbol,InpTimeframe,InpEMALength,0,MODE_EMA,PRICE_HIGH);
   g_emaCloseHandle=iMA(_Symbol,InpTimeframe,InpEMALength,0,MODE_EMA,PRICE_CLOSE);

   if(g_emaHighHandle==INVALID_HANDLE || g_emaCloseHandle==INVALID_HANDLE)
   {
      Print("[PBEMA] Failed to create EMA handles.");
      return INIT_FAILED;
   }

   BuildNewsCalendar();

   g_recoveryDir=0;
   g_recoveryFromSetup=0;
   g_lastM15Bar=iTime(_Symbol,InpTimeframe,0);
   g_wasInNewsWindow=InNewsWindow(TimeCurrent());
   g_postNewsResetPending=false;

   OpenCompactCSV();
   CompactDailySnapshot();

   Log("EA initialised. News events="+IntegerToString(ArraySize(g_newsBelgium))+
       ", broker vs Belgium="+IntegerToString(InpBrokerVsBelgiumHours)+"h");

   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   CompactDailySnapshot();
   if(g_eventCsvHandle!=INVALID_HANDLE) { FileFlush(g_eventCsvHandle); FileClose(g_eventCsvHandle); g_eventCsvHandle=INVALID_HANDLE; }
   if(g_dailyCsvHandle!=INVALID_HANDLE) { FileFlush(g_dailyCsvHandle); FileClose(g_dailyCsvHandle); g_dailyCsvHandle=INVALID_HANDLE; }

   if(g_emaHighHandle!=INVALID_HANDLE)
      IndicatorRelease(g_emaHighHandle);

   if(g_emaCloseHandle!=INVALID_HANDLE)
      IndicatorRelease(g_emaCloseHandle);
}

//====================================================================
// TICK / TRADE EVENTS
//====================================================================

void MainCycle()
{
   RegisterPendingP1FillIfNeeded();

   for(int i=0;i<ArraySize(setups);i++)
      UpdateOpenStateForSetup(i);

   // v10.3.7 safety net: continuously remove orphaned pending limits before
   // any switch/reload/new-entry decision can be made.
   CleanupStalePendingOrders("main cycle");

   EvaluateHybridBasketSwitches();

   // IMPORTANT: clear stale pre-news state BEFORE any new entry/reload decision.
   UpdateNewsTransitionState();

   EvaluateReloadStart();
   EnforceEntryBlocks();

   // v10.3.2: pending limits are already cancelled by EnforceEntryBlocks().
   // Only already-filled setups are managed here: close the whole setup once
   // its combined floating P/L is break-even or better during the news blackout.
   ManageActiveSetupsForNews();

   ManagePositions();
   MaintainScaleOrders();

   HandleNewM15Bar();

   // General 30-minute safety check: deduplicate purely-pending setups and
   // restore a genuinely missing P1 through the existing entry path.
   GeneralWatchdog30m();

   // A new pending P1 can fill immediately after the bar logic.
   RegisterPendingP1FillIfNeeded();

   UpdateStateDebug();
}

void OnTick()
{
   CompactDailySnapshot();
   HourlyZeroExitSafetyScan();

   MainCycle();

}

void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result)
{
   // Re-evaluate immediately after order fills / position closes,
   // mirroring TradingView's calc_on_order_fills behaviour.
   MainCycle();
}
