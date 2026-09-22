//+------------------------------------------------------------------+
//| PB-EMA XAUUSD v10.3.7 - VISUAL REPLICA INDICATOR (no trading)    |
//| Non-trading companion to Versie_09_6M_CSV.mq5.                  |
//| Replays the same EMA pullback / 6-leg grid state machine against |
//| historical bar data (OHLC) purely for visualization/alerts.      |
//| It NEVER calls OrderSend/CTrade - no positions or orders exist.  |
//|                                                                    |
//| Known simplifications vs the live EA (documented, not bugs):     |
//|  - Fills/exits are evaluated on CLOSED bars using high/low, not   |
//|    live tick/broker fills. If a bar's SL and TP are both touched, |
//|    SL is assumed to have happened first (conservative).           |
//|  - The EA's broker-side self-healing watchdogs (stale pending     |
//|    cleanup, hourly zero-exit scan, 30m dedupe watchdog) have no   |
//|    equivalent here since there is no live order/position state.  |
//|  - "SAFE" / news break-even close use raw price distance, not     |
//|    currency P/L (no lot/tick-value conversion needed for viz).    |
//+------------------------------------------------------------------+
#property strict
#property indicator_chart_window
#property indicator_buffers 4
#property indicator_plots   4

#property indicator_type1   DRAW_ARROW
#property indicator_color1  clrDodgerBlue
#property indicator_width1  2
#property indicator_label1  "P1 Buy Signal"

#property indicator_type2   DRAW_ARROW
#property indicator_color2  clrOrangeRed
#property indicator_width2  2
#property indicator_label2  "P1 Sell Signal"

#property indicator_type3   DRAW_ARROW
#property indicator_color3  clrLime
#property indicator_width3  1
#property indicator_label3  "TP Hit"

#property indicator_type4   DRAW_ARROW
#property indicator_color4  clrRed
#property indicator_width4  1
#property indicator_label4  "SL Hit"

//====================================================================
// INPUTS (mirrors the EA where meaningful; execution-only inputs removed)
//====================================================================

input ENUM_TIMEFRAMES InpTimeframe          = PERIOD_M15;
input int      InpEMALength                 = 200;

input double   InpSpacing                   = 3.0;
input double   InpHardSLDistance            = 25.0;
input double   InpP6RecoverySLDistance      = 18.0;
input double   InpBasketOffset              = 1.0;
input int      InpSwitchMinFill             = 4;

input int      InpCooldownMinutes           = 60;

input bool     InpUseNewsFilter             = true;
input int      InpNewsWindowMinutes         = 90;
input bool     InpCloseBasketAtBEInNews     = true;
input int      InpBrokerVsBelgiumHours      = 1;

input bool     InpAllowNewSignals           = true;
input bool     InpShowStateDebug            = true;
input bool     InpShowNewsShading           = true;
input bool     InpAlertOnSignal             = true;
input int      InpMaxSetups                 = 300;

//====================================================================
// CONSTANTS
//====================================================================

#define MAX_LEGS 6
#define OBJ_PREFIX "PBEMA_IND_"

//====================================================================
// SETUP STATE (virtual - price-driven, no orders/positions)
//====================================================================

struct IndSetup
{
   bool     used;
   int      id;
   int      dir;
   double   anchor;
   int      maxFilled;

   bool     tp1,tp2,tp3,tp4,tp5;
   bool     canScale;
   bool     switched;
   bool     reloadUsed;
   bool     basketRecovery;

   bool     deepProtectionActive;
   bool     deepProtectionExit[MAX_LEGS];

   int      tp3TrailStep;
   bool     setupSafe;

   bool     p6RecoveryProtected;
   datetime p6FillBar;

   bool     legFilled[MAX_LEGS];
   bool     legOpen[MAX_LEGS];
   double   entryPrice[MAX_LEGS];
   double   currentSL[MAX_LEGS];
   double   currentTP[MAX_LEGS];
};

IndSetup setups[];

//====================================================================
// GLOBAL STATE
//====================================================================

int      g_nextSetupID          = 1;
int      g_blockerSetupID       = 0;
int      g_biasOverride         = 0;

bool     g_pendingP1             = false;
int      g_pendingSetupID        = 0;
int      g_pendingDir            = 0;
double   g_pendingPrice          = 0.0;
datetime g_lastArmBar            = 0;

bool     g_reloadWaitConfirm     = false;
bool     g_reloadArmed           = false;
int      g_reloadDir             = 0;

int      g_recoveryDir           = 0;
int      g_recoveryFromSetup     = 0;

datetime g_cooldownUntil         = 0;

bool     g_postNewsResetPending  = false;
datetime g_lastPostNewsResetEvent= 0;

string   g_debugLastAction       = "INIT";
int      g_lastAlertedSetupID    = 0;

datetime g_newsBelgium[];

int      g_emaHighHandle = INVALID_HANDLE;
int      g_emaCloseHandle= INVALID_HANDLE;

double   BuyArrow[];
double   SellArrow[];
double   TPArrow[];
double   SLArrow[];

//====================================================================
// BASIC HELPERS
//====================================================================

double NormalizePrice(double price)
{
   int digits=(int)SymbolInfoInteger(_Symbol,SYMBOL_DIGITS);
   return NormalizeDouble(price,digits);
}

datetime BelgiumToServer(datetime belgiumTime) { return belgiumTime + InpBrokerVsBelgiumHours*3600; }

datetime MakeBelgiumTime(int y,int mon,int d,int h,int m)
{
   MqlDateTime dt; ZeroMemory(dt);
   dt.year=y; dt.mon=mon; dt.day=d; dt.hour=h; dt.min=m; dt.sec=0;
   return StructToTime(dt);
}

void AddNewsBelgium(int y,int mon,int d,int h,int m)
{
   int n=ArraySize(g_newsBelgium);
   ArrayResize(g_newsBelgium,n+1);
   g_newsBelgium[n]=MakeBelgiumTime(y,mon,d,h,m);
}

// Same audited USD red-folder calendar as the EA (Sep 2025 -> Feb 2026).
void BuildNewsCalendar()
{
   ArrayResize(g_newsBelgium,0);

   AddNewsBelgium(2025,9,2,16,0);
   AddNewsBelgium(2025,9,3,16,0);
   AddNewsBelgium(2025,9,4,14,15);
   AddNewsBelgium(2025,9,4,14,30);
   AddNewsBelgium(2025,9,4,16,0);
   AddNewsBelgium(2025,9,5,14,30);
   AddNewsBelgium(2025,9,9,16,0);
   AddNewsBelgium(2025,9,10,14,30);
   AddNewsBelgium(2025,9,11,14,30);
   AddNewsBelgium(2025,9,12,16,0);
   AddNewsBelgium(2025,9,16,14,30);
   AddNewsBelgium(2025,9,17,20,0);
   AddNewsBelgium(2025,9,17,20,30);
   AddNewsBelgium(2025,9,25,14,30);
   AddNewsBelgium(2025,9,26,14,30);
   AddNewsBelgium(2025,9,30,16,0);

   AddNewsBelgium(2025,10,1,14,15);
   AddNewsBelgium(2025,10,1,16,0);
   AddNewsBelgium(2025,10,3,16,0);
   AddNewsBelgium(2025,10,10,16,0);
   AddNewsBelgium(2025,10,24,14,30);
   AddNewsBelgium(2025,10,29,19,0);
   AddNewsBelgium(2025,10,29,19,30);

   AddNewsBelgium(2025,11,3,16,0);
   AddNewsBelgium(2025,11,5,14,15);
   AddNewsBelgium(2025,11,5,16,0);
   AddNewsBelgium(2025,11,7,16,0);
   AddNewsBelgium(2025,11,20,14,30);
   AddNewsBelgium(2025,11,25,14,30);

   AddNewsBelgium(2025,12,1,16,0);
   AddNewsBelgium(2025,12,3,14,15);
   AddNewsBelgium(2025,12,3,16,0);
   AddNewsBelgium(2025,12,5,16,0);
   AddNewsBelgium(2025,12,9,16,0);
   AddNewsBelgium(2025,12,10,20,0);
   AddNewsBelgium(2025,12,10,20,30);
   AddNewsBelgium(2025,12,16,14,30);

   AddNewsBelgium(2026,1,5,16,0);
   AddNewsBelgium(2026,1,7,14,15);
   AddNewsBelgium(2026,1,7,16,0);
   AddNewsBelgium(2026,1,9,14,30);
   AddNewsBelgium(2026,1,9,16,0);
   AddNewsBelgium(2026,1,13,14,30);
   AddNewsBelgium(2026,1,14,14,30);
   AddNewsBelgium(2026,1,28,20,0);
   AddNewsBelgium(2026,1,28,20,30);
   AddNewsBelgium(2026,1,29,14,30);
   AddNewsBelgium(2026,1,30,14,30);

   AddNewsBelgium(2026,2,2,16,0);
   AddNewsBelgium(2026,2,4,14,15);
   AddNewsBelgium(2026,2,4,16,0);
   AddNewsBelgium(2026,2,6,14,30);
   AddNewsBelgium(2026,2,6,16,0);
   AddNewsBelgium(2026,2,11,14,30);
   AddNewsBelgium(2026,2,13,14,30);
   AddNewsBelgium(2026,2,18,14,30);
   AddNewsBelgium(2026,2,27,14,30);
}

bool InNewsWindow(datetime serverTime)
{
   if(!InpUseNewsFilter) return false;
   int window=InpNewsWindowMinutes*60;
   for(int i=0;i<ArraySize(g_newsBelgium);i++)
   {
      datetime eventServer=BelgiumToServer(g_newsBelgium[i]);
      if(MathAbs((long)(serverTime-eventServer))<=window)
         return true;
   }
   return false;
}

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

bool InCooldown(datetime now) { return (g_cooldownUntil>0 && now<g_cooldownUntil); }

//====================================================================
// PRICE LEVEL FORMULAS (identical math to the EA)
//====================================================================

double LegEntryPrice(const IndSetup &s,int leg)
{
   return NormalizePrice(s.anchor - s.dir*InpSpacing*(leg-1));
}

double EffectiveHardSL(const IndSetup &s)
{
   double dist=(s.p6RecoveryProtected ? InpP6RecoverySLDistance : InpHardSLDistance);
   return NormalizePrice(s.anchor - s.dir*dist);
}

double BasketStop(const IndSetup &s)
{
   double p2=(s.entryPrice[1]>0.0 ? s.entryPrice[1] : LegEntryPrice(s,2));
   return NormalizePrice(p2 + s.dir*InpBasketOffset);
}

int TargetSlotForLeg(const IndSetup &s,int leg)
{
   int slot=leg;
   for(int p=0;p<leg-1;p++)
      if(s.deepProtectionExit[p])
         slot--;
   return MathMax(1,slot);
}

double TargetDistanceForSlot(const IndSetup &s,int slot)
{
   if(slot==1) return (s.maxFilled>=2 ? 5.0 : 10.0);
   if(slot==2) return 10.0;
   if(slot==3) return 20.0;
   if(slot==4) return 25.0;
   if(slot==5) return (s.tp4 ? 50.0 : (s.tp3 ? 45.0 : 40.0));
   return (s.tp5 ? 75.0 : (s.tp4 ? 70.0 : (s.tp3 ? 65.0 : 60.0)));
}

double TargetPrice(const IndSetup &s,int leg)
{
   int slot=TargetSlotForLeg(s,leg);
   return NormalizePrice(s.anchor + s.dir*TargetDistanceForSlot(s,slot));
}

double TP3LatchedTrailSL(const IndSetup &s)
{
   if(!s.tp3) return 0.0;
   int step=MathMax(s.tp3TrailStep,0);
   double lockedProfit=5.0+5.0*step;
   return NormalizePrice(s.anchor + s.dir*lockedProfit);
}

//====================================================================
// SETUP HELPERS
//====================================================================

int FindSetupIndex(int sid)
{
   for(int i=0;i<ArraySize(setups);i++)
      if(setups[i].used && setups[i].id==sid) return i;
   return -1;
}

bool SetupHasAnyOpen(int idx)
{
   for(int p=0;p<MAX_LEGS;p++)
      if(setups[idx].legOpen[p]) return true;
   return false;
}

bool SetupHasAnyOpenFromLeg2(int idx)
{
   for(int p=1;p<MAX_LEGS;p++)
      if(setups[idx].legOpen[p]) return true;
   return false;
}

bool AnyStrategyOpen()
{
   for(int i=0;i<ArraySize(setups);i++)
      if(setups[i].used && SetupHasAnyOpen(i)) return true;
   return false;
}

int CreateSetup(int sid,int dir,double anchor)
{
   if(ArraySize(setups)>=InpMaxSetups) return -1;
   int n=ArraySize(setups);
   ArrayResize(setups,n+1);

   IndSetup s;
   s.used=true; s.id=sid; s.dir=dir; s.anchor=anchor; s.maxFilled=1;
   s.tp1=false; s.tp2=false; s.tp3=false; s.tp4=false; s.tp5=false;
   s.canScale=true; s.switched=false; s.reloadUsed=false; s.basketRecovery=false;
   s.deepProtectionActive=false; s.tp3TrailStep=0; s.setupSafe=false;
   s.p6RecoveryProtected=false; s.p6FillBar=0;

   for(int p=0;p<MAX_LEGS;p++)
   {
      s.deepProtectionExit[p]=false;
      s.legFilled[p]=false; s.legOpen[p]=false;
      s.entryPrice[p]=0.0; s.currentSL[p]=0.0; s.currentTP[p]=0.0;
   }
   s.legFilled[0]=true; s.legOpen[0]=true; s.entryPrice[0]=anchor;
   s.currentSL[0]=EffectiveHardSL(s);
   s.currentTP[0]=TargetPrice(s,1);

   setups[n]=s;
   g_blockerSetupID=sid;
   return n;
}

void ClearPendingP1()
{
   g_pendingP1=false; g_pendingSetupID=0; g_pendingDir=0; g_pendingPrice=0.0;
}

//====================================================================
// PER-BAR REPLAY
//====================================================================

int ClosedBarPB(int i,const double &close[],const double &emaTop[],const double &emaBot[])
{
   if(close[i]>emaTop[i]) return 1;
   if(close[i]<emaBot[i]) return -1;
   return 0;
}

// Forward declaration: defined below, called from ProcessBar() above its definition.
bool ArmNewP1(int dir,int i,const datetime &time[],const double &emaTop[],const double &emaBot[]);

void SetSLTight(double &sl,int dir,double candidate)
{
   if(candidate<=0.0) return;
   if(sl<=0.0) { sl=candidate; return; }
   sl=(dir==1 ? MathMax(sl,candidate) : MathMin(sl,candidate));
}

void ProcessBar(int i,const datetime &time[],const double &high[],const double &low[],
                 const double &close[],const double &emaTop[],const double &emaBot[],bool isLiveBar)
{
   datetime bar=time[i];
   bool news=InNewsWindow(bar);
   bool cool=InCooldown(bar);

   //--- 1) P1 pending fill -> create setup ---------------------------------
   if(g_pendingP1)
   {
      bool filled=(g_pendingDir==1 ? low[i]<=g_pendingPrice : high[i]>=g_pendingPrice);
      if(filled)
      {
         int idx=CreateSetup(g_pendingSetupID,g_pendingDir,g_pendingPrice);
         ClearPendingP1();
      }
   }

   //--- 2) per-setup scale fills, protection, exits ------------------------
   for(int si=0;si<ArraySize(setups);si++)
   {
      if(!setups[si].used || setups[si].switched) continue;
      IndSetup s=setups[si];

      // Deep-zone protection trigger (P5/P6 filled, price recovers to P1+/-1).
      if(!s.deepProtectionActive && !s.tp1 && s.maxFilled>=5)
      {
         double favorable=(s.dir==1 ? high[i] : low[i]);
         double trigger=s.anchor+s.dir*1.0;
         bool recovered=(s.dir==1 ? favorable>=trigger : favorable<=trigger);
         if(recovered)
         {
            s.deepProtectionActive=true;
            g_debugLastAction="DEEP PROTECTION ACTIVE S"+IntegerToString(s.id);
         }
      }

      // Scale-leg fills (P2-P6), gated by canScale/tp1/switched/news/deep-protection.
      if(s.canScale && !s.tp1 && !s.deepProtectionActive && !news)
      {
         for(int leg=2;leg<=6;leg++)
         {
            int p=leg-1;
            if(s.legFilled[p]) continue;
            double ep=LegEntryPrice(s,leg);
            bool legFilled=(s.dir==1 ? low[i]<=ep : high[i]>=ep);
            if(legFilled)
            {
               s.legFilled[p]=true; s.legOpen[p]=true; s.entryPrice[p]=ep;
               s.currentSL[p]=EffectiveHardSL(s);
               s.currentTP[p]=TargetPrice(s,leg);
               s.maxFilled=MathMax(s.maxFilled,leg);
               if(leg==6) s.p6FillBar=bar;
            }
         }
      }

      // P6 -> P3 recovery: hard SL tightens once a LATER bar recovers to P3.
      if(s.maxFilled>=6 && !s.p6RecoveryProtected && s.p6FillBar>0 && bar>s.p6FillBar)
      {
         double p3=LegEntryPrice(s,3);
         bool recovered=(s.dir==1 ? high[i]>=p3 : low[i]<=p3);
         if(recovered)
         {
            s.p6RecoveryProtected=true;
            g_debugLastAction="P6->P3 recovery S"+IntegerToString(s.id)+" SL tightened";
         }
      }

      // Open-leg exit checks.
      for(int leg=1;leg<=6;leg++)
      {
         int p=leg-1;
         if(!s.legOpen[p]) continue;

         double sl=EffectiveHardSL(s);
         int slot=TargetSlotForLeg(s,leg);
         double tp=TargetDistanceForSlot(s,slot);
         tp=NormalizePrice(s.anchor+s.dir*tp);

         if(s.tp1 && slot>=2)
            sl=BasketStop(s);

         if(s.deepProtectionActive && !s.tp1)
         {
            double prot=NormalizePrice(s.entryPrice[p]+s.dir*1.0);
            sl=(s.dir==1 ? MathMax(sl,prot) : MathMin(sl,prot));
         }

         if(s.tp3 && slot>=4)
         {
            double trail=TP3LatchedTrailSL(s);
            sl=(s.dir==1 ? MathMax(sl,trail) : MathMin(sl,trail));
         }

         // Never loosen a previously computed SL.
         SetSLTight(s.currentSL[p],s.dir,sl);
         sl=s.currentSL[p];
         s.currentTP[p]=tp;

         bool hitSL=(s.dir==1 ? low[i]<=sl : high[i]>=sl);
         bool hitTP=(s.dir==1 ? high[i]>=tp : low[i]<=tp);

         if(hitSL && hitTP)
            hitTP=false; // ambiguous same-bar touch: conservative SL-first assumption

         if(hitTP)
         {
            s.legOpen[p]=false;
            TPArrow[i]=tp;
            if(slot==1 && !s.tp1)      { s.tp1=true; s.canScale=false; }
            else if(slot==2 && !s.tp2) { s.tp2=true; }
            else if(slot==3 && !s.tp3) { s.tp3=true; }
            else if(slot==4 && !s.tp4) { s.tp4=true; }
            else if(slot==5 && !s.tp5) { s.tp5=true; }
         }
         else if(hitSL)
         {
            s.legOpen[p]=false;
            SLArrow[i]=sl;

            bool protectionExit=(s.deepProtectionActive && !s.tp1 &&
                                  MathAbs(sl-(s.entryPrice[p]+s.dir*1.0))<=1e-6);
            bool basketExit=(s.tp1 && slot>=2 &&
                              MathAbs(sl-BasketStop(s))<=1e-6);

            if(protectionExit)
               s.deepProtectionExit[p]=true;
            else if(basketExit)
            {
               if(leg==2 && !s.tp2 && !s.basketRecovery)
                  s.basketRecovery=true;
            }
            else
            {
               // Genuine hard-SL: flip bias, arm recovery lock, start cooldown.
               s.switched=true; s.canScale=false;
               g_biasOverride=-s.dir;
               g_recoveryDir=g_biasOverride;
               g_recoveryFromSetup=s.id;
               g_cooldownUntil=bar+InpCooldownMinutes*60;
               ClearPendingP1();
               g_reloadWaitConfirm=false; g_reloadArmed=false; g_reloadDir=0;
               g_debugLastAction="HARD SL S"+IntegerToString(s.id)+" => RECOVERY "+(g_recoveryDir==1?"BUY":"SELL");
            }
         }
      }

      // SAFE latch: every open leg's SL is at/beyond its own entry.
      if(!s.setupSafe)
      {
         bool anyOpen=false, safe=true;
         for(int p=0;p<MAX_LEGS;p++)
         {
            if(!s.legOpen[p]) continue;
            anyOpen=true;
            bool ok=(s.dir==1 ? s.currentSL[p]>=s.entryPrice[p] : s.currentSL[p]<=s.entryPrice[p]);
            if(!ok) { safe=false; break; }
         }
         if(anyOpen && safe) s.setupSafe=true;
      }

      setups[si]=s;
   }

   //--- 3) hybrid basket switches ------------------------------------------
   for(int si=0;si<ArraySize(setups);si++)
   {
      if(!setups[si].used || setups[si].switched) continue;
      IndSetup s=setups[si];

      if(s.deepProtectionActive && !s.tp1 && s.maxFilled>=5 && !SetupHasAnyOpen(si))
      {
         s.switched=true; s.canScale=false;
         g_biasOverride=-s.dir; g_recoveryDir=g_biasOverride; g_recoveryFromSetup=s.id;
         ClearPendingP1();
         g_reloadWaitConfirm=false; g_reloadArmed=false; g_reloadDir=0;
         g_debugLastAction="DEEP BE+1 SWITCH S"+IntegerToString(s.id)+" => RECOVERY "+(g_recoveryDir==1?"BUY":"SELL");
      }
      else if(s.basketRecovery && !s.tp2 && s.maxFilled>=InpSwitchMinFill && !SetupHasAnyOpenFromLeg2(si))
      {
         s.switched=true; s.canScale=false;
         g_biasOverride=-s.dir; g_recoveryDir=g_biasOverride; g_recoveryFromSetup=s.id;
         ClearPendingP1();
         g_reloadWaitConfirm=false; g_reloadArmed=false; g_reloadDir=0;
         g_debugLastAction="BASKET SWITCH S"+IntegerToString(s.id)+" => RECOVERY "+(g_recoveryDir==1?"BUY":"SELL");
      }
      setups[si]=s;
   }

   //--- 4) news transition / post-news hard reset --------------------------
   datetime completed=MostRecentCompletedNewsEvent(bar);
   if(completed>g_lastPostNewsResetEvent) g_postNewsResetPending=true;
   if(g_postNewsResetPending && !news && !AnyStrategyOpen())
   {
      ClearPendingP1();
      g_blockerSetupID=0; g_biasOverride=0; g_recoveryDir=0; g_recoveryFromSetup=0;
      g_reloadWaitConfirm=false; g_reloadArmed=false; g_reloadDir=0;
      g_lastArmBar=0;
      g_postNewsResetPending=false; g_lastPostNewsResetEvent=completed;
      g_debugLastAction="HARD POST-NEWS RESET";
   }

   //--- 5) reload start (TP2 reached on blocker setup) ---------------------
   if(g_blockerSetupID!=0 && g_recoveryDir==0 && !cool && !news)
   {
      int idx=FindSetupIndex(g_blockerSetupID);
      if(idx>=0 && setups[idx].tp2 && !setups[idx].reloadUsed)
      {
         bool biasOK=(g_biasOverride==0 || g_biasOverride==setups[idx].dir);
         if(biasOK)
         {
            g_reloadWaitConfirm=true; g_reloadArmed=false; g_reloadDir=setups[idx].dir;
            setups[idx].reloadUsed=true;
         }
      }
   }

   //--- 6) entry blocks (news/cooldown) ------------------------------------
   if(news || cool)
   {
      if(g_pendingP1) ClearPendingP1();
      if(news && g_blockerSetupID!=0)
      {
         int idx=FindSetupIndex(g_blockerSetupID);
         if(idx>=0 && setups[idx].tp2) setups[idx].reloadUsed=false;
      }
      g_reloadWaitConfirm=false; g_reloadArmed=false; g_reloadDir=0;
   }

   //--- 7) close baskets at BE during news (price-distance approximation) --
   if(InpCloseBasketAtBEInNews && news)
   {
      for(int si=0;si<ArraySize(setups);si++)
      {
         if(!setups[si].used || !SetupHasAnyOpen(si) || setups[si].setupSafe) continue;
         IndSetup s=setups[si];
         double floating=0.0;
         for(int p=0;p<MAX_LEGS;p++)
            if(s.legOpen[p]) floating+=s.dir*(close[i]-s.entryPrice[p]);
         if(floating>=0.0)
         {
            for(int p=0;p<MAX_LEGS;p++) s.legOpen[p]=false;
            setups[si]=s;
            g_debugLastAction="NEWS basket closed at/above BE S"+IntegerToString(s.id);
         }
      }
   }

   //--- 8) new-bar arming logic ---------------------------------------------
   int pb=ClosedBarPB(i,close,emaTop,emaBot);

   if(g_pendingP1 && pb==-g_pendingDir)
      ClearPendingP1();

   if(g_reloadWaitConfirm && !cool && !news)
   {
      if(pb==g_reloadDir) { g_reloadWaitConfirm=false; g_reloadArmed=true; }
      else if(pb==-g_reloadDir) { g_reloadWaitConfirm=false; g_reloadArmed=false; g_reloadDir=0; }
   }

   if(!InpAllowNewSignals || news || cool)
      return;

   bool armedThisBar=false;

   if(g_recoveryDir!=0)
   {
      if(!g_pendingP1 && pb==g_recoveryDir)
      {
         armedThisBar=ArmNewP1(pb,i,time,emaTop,emaBot);
         if(armedThisBar) { g_recoveryDir=0; g_recoveryFromSetup=0; }
      }
      if(!armedThisBar) return;
   }
   else
   {
      bool blockerUnlocked=true;
      if(g_blockerSetupID!=0)
      {
         int idx=FindSetupIndex(g_blockerSetupID);
         if(idx>=0)
         {
            bool fullyClosed=setups[idx].legFilled[0] && !SetupHasAnyOpen(idx);
            blockerUnlocked=(setups[idx].tp2 || setups[idx].switched || fullyClosed);
         }
      }
      if(!blockerUnlocked) return;

      if(g_reloadArmed && !g_pendingP1)
      {
         bool biasOK=(g_biasOverride==0 || g_biasOverride==g_reloadDir);
         if(biasOK)
         {
            g_reloadArmed=false;
            ArmNewP1(g_reloadDir,i,time,emaTop,emaBot);
            return;
         }
      }

      if(g_pendingP1 || g_reloadWaitConfirm || g_reloadArmed) return;

      int wanted=(g_biasOverride!=0 ? g_biasOverride : pb);
      if(pb!=0 && g_biasOverride!=0 && g_biasOverride!=pb)
      {
         g_biasOverride=0;
         wanted=pb;
      }

      if(wanted!=0 && wanted==pb)
         ArmNewP1(pb,i,time,emaTop,emaBot);
   }
}

bool ArmNewP1(int dir,int i,const datetime &time[],const double &emaTop[],const double &emaBot[])
{
   if(g_pendingP1) return false;
   if(time[i]==g_lastArmBar) return false;

   double price=(dir==1 ? emaTop[i] : emaBot[i]);
   price=NormalizePrice(price);

   g_pendingP1=true;
   g_pendingSetupID=g_nextSetupID++;
   g_pendingDir=dir;
   g_pendingPrice=price;
   g_lastArmBar=time[i];

   if(dir==1) BuyArrow[i]=price; else SellArrow[i]=price;

   g_debugLastAction="Armed S"+IntegerToString(g_pendingSetupID)+" "+(dir==1?"BUY":"SELL")+" @ "+DoubleToString(price,_Digits);

   if(InpAlertOnSignal && g_pendingSetupID>g_lastAlertedSetupID)
   {
      g_lastAlertedSetupID=g_pendingSetupID;
      Alert(_Symbol," PB-EMA signal: ",(dir==1?"BUY":"SELL")," setup S",g_pendingSetupID," @ ",DoubleToString(price,_Digits));
      PlaySound("alert.wav");
   }

   return true;
}

//====================================================================
// DRAWING
//====================================================================

void DeleteIndicatorObjects()
{
   int total=ObjectsTotal(0,0,-1);
   for(int i=total-1;i>=0;i--)
   {
      string name=ObjectName(0,i,0,-1);
      if(StringFind(name,OBJ_PREFIX)==0)
         ObjectDelete(0,name);
   }
}

void DrawNewsShading()
{
   if(!InpShowNewsShading) return;

   for(int i=0;i<ArraySize(g_newsBelgium);i++)
   {
      datetime evt=BelgiumToServer(g_newsBelgium[i]);
      datetime from=evt-InpNewsWindowMinutes*60;
      datetime to=evt+InpNewsWindowMinutes*60;

      string n1=OBJ_PREFIX+"NEWS_"+IntegerToString(i)+"_A";
      string n2=OBJ_PREFIX+"NEWS_"+IntegerToString(i)+"_B";

      ObjectCreate(0,n1,OBJ_VLINE,0,from,0);
      ObjectSetInteger(0,n1,OBJPROP_COLOR,clrGoldenrod);
      ObjectSetInteger(0,n1,OBJPROP_STYLE,STYLE_DOT);
      ObjectSetInteger(0,n1,OBJPROP_BACK,true);

      ObjectCreate(0,n2,OBJ_VLINE,0,to,0);
      ObjectSetInteger(0,n2,OBJPROP_COLOR,clrGoldenrod);
      ObjectSetInteger(0,n2,OBJPROP_STYLE,STYLE_DOT);
      ObjectSetInteger(0,n2,OBJPROP_BACK,true);
   }
}

void DrawLatestSetupLevels(datetime lastBarTime)
{
   // Clear previous level lines each refresh; only the newest live setup is drawn.
   for(int i=ObjectsTotal(0,0,-1)-1;i>=0;i--)
   {
      string name=ObjectName(0,i,0,-1);
      if(StringFind(name,OBJ_PREFIX+"LVL_")==0)
         ObjectDelete(0,name);
   }

   int newestIdx=-1;
   for(int i=0;i<ArraySize(setups);i++)
      if(setups[i].used && (newestIdx<0 || setups[i].id>setups[newestIdx].id))
         newestIdx=i;

   if(newestIdx<0) return;
   IndSetup s=setups[newestIdx];

   for(int leg=1;leg<=6;leg++)
   {
      int p=leg-1;
      if(!s.legFilled[p]) continue;
      string name=OBJ_PREFIX+"LVL_P"+IntegerToString(leg);
      ObjectCreate(0,name,OBJ_HLINE,0,0,s.entryPrice[p]);
      ObjectSetInteger(0,name,OBJPROP_COLOR,clrSilver);
      ObjectSetInteger(0,name,OBJPROP_STYLE,STYLE_DOT);
      ObjectSetString(0,name,OBJPROP_TEXT,"S"+IntegerToString(s.id)+"-P"+IntegerToString(leg));
   }

   if(SetupHasAnyOpen(newestIdx))
   {
      double sl=0.0,tp=0.0;
      for(int p=0;p<MAX_LEGS;p++)
      {
         if(!s.legOpen[p]) continue;
         sl=(s.dir==1 ? MathMax(sl==0.0?s.currentSL[p]:sl,s.currentSL[p]) : (sl==0.0?s.currentSL[p]:MathMin(sl,s.currentSL[p])));
         tp=s.currentTP[p];
      }
      string slName=OBJ_PREFIX+"LVL_SL";
      ObjectCreate(0,slName,OBJ_HLINE,0,0,sl);
      ObjectSetInteger(0,slName,OBJPROP_COLOR,clrRed);
      ObjectSetInteger(0,slName,OBJPROP_STYLE,STYLE_DASH);
      ObjectSetString(0,slName,OBJPROP_TEXT,"Current SL");

      string tpName=OBJ_PREFIX+"LVL_TP";
      ObjectCreate(0,tpName,OBJ_HLINE,0,0,tp);
      ObjectSetInteger(0,tpName,OBJPROP_COLOR,clrLime);
      ObjectSetInteger(0,tpName,OBJPROP_STYLE,STYLE_DASH);
      ObjectSetString(0,tpName,OBJPROP_TEXT,"Next TP");
   }
}

void UpdateCommentPanel(datetime now)
{
   if(!InpShowStateDebug) { Comment(""); return; }

   bool news=InNewsWindow(now);
   bool cool=InCooldown(now);

   string state="NORMAL";
   if(news) state="NEWS BLOCK";
   else if(cool) state="COOLDOWN";
   else if(g_recoveryDir!=0) state="RECOVERY "+(g_recoveryDir==1?"BUY":"SELL");
   else if(g_reloadWaitConfirm) state="TP2 RELOAD WAIT CONFIRM";
   else if(g_reloadArmed) state="TP2 RELOAD ARMED";
   else if(g_pendingP1) state="P1 PENDING "+string(g_pendingDir==1?"BUY":"SELL");

   Comment("PB-EMA v10.3.7 INDICATOR (VISUAL ONLY - NO ORDERS PLACED)\n",
           "STATE: ",state,"\n",
           "BLOCKER: ",(g_blockerSetupID==0?"NONE":IntegerToString(g_blockerSetupID)),"\n",
           "RECOVERY: ",(g_recoveryDir==0?"NONE":(g_recoveryDir==1?"BUY":"SELL")),
           " | RELOAD: ",(g_reloadDir==0?"NONE":(g_reloadDir==1?"BUY":"SELL")),"\n",
           "PENDING P1: ",(g_pendingP1?"YES":"NO"),"\n",
           "LAST ACTION: ",g_debugLastAction);
}

//====================================================================
// LIFECYCLE
//====================================================================

int OnInit()
{
   SetIndexBuffer(0,BuyArrow,INDICATOR_DATA);
   SetIndexBuffer(1,SellArrow,INDICATOR_DATA);
   SetIndexBuffer(2,TPArrow,INDICATOR_DATA);
   SetIndexBuffer(3,SLArrow,INDICATOR_DATA);

   PlotIndexSetInteger(0,PLOT_ARROW,233);
   PlotIndexSetInteger(1,PLOT_ARROW,234);
   PlotIndexSetInteger(2,PLOT_ARROW,159);
   PlotIndexSetInteger(3,PLOT_ARROW,251);

   PlotIndexSetDouble(0,PLOT_EMPTY_VALUE,EMPTY_VALUE);
   PlotIndexSetDouble(1,PLOT_EMPTY_VALUE,EMPTY_VALUE);
   PlotIndexSetDouble(2,PLOT_EMPTY_VALUE,EMPTY_VALUE);
   PlotIndexSetDouble(3,PLOT_EMPTY_VALUE,EMPTY_VALUE);

   g_emaHighHandle=iMA(_Symbol,InpTimeframe,InpEMALength,0,MODE_EMA,PRICE_HIGH);
   g_emaCloseHandle=iMA(_Symbol,InpTimeframe,InpEMALength,0,MODE_EMA,PRICE_CLOSE);
   if(g_emaHighHandle==INVALID_HANDLE || g_emaCloseHandle==INVALID_HANDLE)
      return INIT_FAILED;

   BuildNewsCalendar();
   DrawNewsShading();

   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   DeleteIndicatorObjects();
   Comment("");
   if(g_emaHighHandle!=INVALID_HANDLE) IndicatorRelease(g_emaHighHandle);
   if(g_emaCloseHandle!=INVALID_HANDLE) IndicatorRelease(g_emaCloseHandle);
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
   if(rates_total<InpEMALength+5) return 0;

   double emaTop[],emaBot[];
   ArraySetAsSeries(emaTop,false);
   ArraySetAsSeries(emaBot,false);

   if(CopyBuffer(g_emaHighHandle,0,0,rates_total,emaTop)<=0) return prev_calculated;
   if(CopyBuffer(g_emaCloseHandle,0,0,rates_total,emaBot)<=0) return prev_calculated;

   bool firstPass=(prev_calculated==0);
   int start=(prev_calculated>1 ? prev_calculated-1 : InpEMALength+1);
   if(start<1) start=1;

   if(firstPass)
   {
      ArrayResize(setups,0);
      g_nextSetupID=1; g_blockerSetupID=0; g_biasOverride=0;
      ClearPendingP1(); g_lastArmBar=0;
      g_reloadWaitConfirm=false; g_reloadArmed=false; g_reloadDir=0;
      g_recoveryDir=0; g_recoveryFromSetup=0; g_cooldownUntil=0;
      g_postNewsResetPending=false; g_lastPostNewsResetEvent=0;
      g_debugLastAction="INIT"; g_lastAlertedSetupID=0;
   }

   for(int i=start;i<rates_total;i++)
   {
      BuyArrow[i]=EMPTY_VALUE; SellArrow[i]=EMPTY_VALUE;
      TPArrow[i]=EMPTY_VALUE;  SLArrow[i]=EMPTY_VALUE;

      bool isLiveBar=(!firstPass && i==rates_total-1);
      ProcessBar(i,time,high,low,close,emaTop,emaBot,isLiveBar);
   }

   DrawLatestSetupLevels(time[rates_total-1]);
   UpdateCommentPanel(time[rates_total-1]);

   return rates_total;
}
