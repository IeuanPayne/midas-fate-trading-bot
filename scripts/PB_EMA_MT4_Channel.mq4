#property strict
#property indicator_chart_window
#property indicator_buffers 9

#property indicator_color1 clrSilver     // ema1 (base channel, off by default)
#property indicator_color2 clrSilver     // ema2
#property indicator_color3 clrSilver     // ema3
#property indicator_color4 clrSilver     // ema4
#property indicator_color5 clrSilver     // ema5
#property indicator_color6 clrDodgerBlue // anchor high EMA
#property indicator_color7 clrOrange     // anchor close EMA
#property indicator_color8 clrLime       // long signal arrow
#property indicator_color9 clrRed        // short signal arrow

input int    Ema1Len            = 8;
input int    Ema2Len            = 13;
input int    Ema3Len            = 21;
input int    Ema4Len            = 34;
input int    Ema5Len            = 55;
input int    AnchorEmaLen       = 200;
input bool   ShowBaseEmaChannel = false;
input bool   ShowAnchorBand     = true;

// "200 Channel Retest (Spec v2)" signal inputs - same semantics as the Pine
// script / PB_EMA_MT4_Bridge.mq4 EA, ported here purely for visual plotting.
input double SpecMinConfirmPips   = 40.0;
input double BiasChangeMinPips    = 0.0;  // close must be this far beyond the channel to flip the bias
input double SpecPipSize          = 0.1;
input bool   SpecEntryOnTouch     = true;
input int    SpecRetestExpiryBars = 0;    // 0 = off
input int    AlertCooldownMinutes = 30;   // 0 = off
input bool   EnableAlerts         = true; // Alert()/SendNotification() on live signals (never for historical backfill)
input int    HistoryBarsToScan    = 5000; // caps the one-time full-history pass so attach/reload doesn't trip MT4's "indicator too slow" warning

double ema1Buf[], ema2Buf[], ema3Buf[], ema4Buf[], ema5Buf[];
double anchorHighBuf[], anchorCloseBuf[];
double longSignalBuf[], shortSignalBuf[];

string   specLastOuterState    = "IN_CHANNEL";
string   specArmedRetest       = "NONE";
int      specBarsSinceArm      = 0;
double   specTop               = 0.0;
double   specBot                = 0.0;
double   specMinConfirmDist     = 0.0;
double   biasChangeMinDist      = 0.0;
int      specArmGeneration      = 0;
int      specFiredGeneration    = -1;
bool     specTouchFiredThisBar  = false;
datetime lastConfirmedBarTime   = 0;
datetime lastAlertBarTime       = 0;
bool     historyProcessed       = false; // true once the initial full-history pass has completed

int OnInit()
{
   SetIndexBuffer(0, ema1Buf);
   SetIndexBuffer(1, ema2Buf);
   SetIndexBuffer(2, ema3Buf);
   SetIndexBuffer(3, ema4Buf);
   SetIndexBuffer(4, ema5Buf);
   SetIndexBuffer(5, anchorHighBuf);
   SetIndexBuffer(6, anchorCloseBuf);
   SetIndexBuffer(7, longSignalBuf);
   SetIndexBuffer(8, shortSignalBuf);

   int baseStyle = ShowBaseEmaChannel ? DRAW_LINE : DRAW_NONE;
   for (int i = 0; i < 5; i++)
      SetIndexStyle(i, baseStyle);

   // Plain lines instead of DRAW_FILLING - the fill style is unreliable across
   // MT4 builds/brokers (confirmed not rendering despite valid buffer data).
   int anchorStyle = ShowAnchorBand ? DRAW_LINE : DRAW_NONE;
   SetIndexStyle(5, anchorStyle, STYLE_SOLID, 2);
   SetIndexStyle(6, anchorStyle, STYLE_SOLID, 2);
   SetIndexLabel(5, "Anchor High EMA");
   SetIndexLabel(6, "Anchor Close EMA");

   SetIndexStyle(7, DRAW_ARROW);
   SetIndexArrow(7, 233); // up arrow
   SetIndexEmptyValue(7, EMPTY_VALUE);
   SetIndexLabel(7, "Long Signal");

   SetIndexStyle(8, DRAW_ARROW);
   SetIndexArrow(8, 234); // down arrow
   SetIndexEmptyValue(8, EMPTY_VALUE);
   SetIndexLabel(8, "Short Signal");

   specMinConfirmDist = SpecMinConfirmPips * SpecPipSize;
   biasChangeMinDist = BiasChangeMinPips * SpecPipSize;

   return (INIT_SUCCEEDED);
}

// Mirrors PB_EMA_MT4_Bridge.mq4's ProcessConfirmedBar(), parameterized by shift
// so the same logic can replay the full bar history, not just the live bar.
void ProcessConfirmedBar(int shift)
{
   double anchorHigh  = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, shift);
   double anchorClose = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, shift);
   specTop = MathMax(anchorHigh, anchorClose);
   specBot = MathMin(anchorHigh, anchorClose);

   string specState = "IN_CHANNEL";
   if (Close[shift] > specTop + biasChangeMinDist)
      specState = "ABOVE";
   else if (Close[shift] < specBot - biasChangeMinDist)
      specState = "BELOW";

   if (specState != "IN_CHANNEL" && specState != specLastOuterState)
   {
      if (specLastOuterState == "BELOW" && specState == "ABOVE")
      {
         specArmedRetest = "PENDING_BULL";
         specBarsSinceArm = 0;
         specArmGeneration++;
      }
      else if (specLastOuterState == "ABOVE" && specState == "BELOW")
      {
         specArmedRetest = "PENDING_BEAR";
         specBarsSinceArm = 0;
         specArmGeneration++;
      }
      specLastOuterState = specState;
   }

   if (specArmedRetest == "PENDING_BULL")
   {
      if (specBarsSinceArm >= 1 && High[shift] >= specTop + specMinConfirmDist)
         specArmedRetest = "BULL";
      specBarsSinceArm++;
   }
   else if (specArmedRetest == "PENDING_BEAR")
   {
      if (specBarsSinceArm >= 1 && Low[shift] <= specBot - specMinConfirmDist)
         specArmedRetest = "BEAR";
      specBarsSinceArm++;
   }
   else if (specArmedRetest != "NONE")
   {
      specBarsSinceArm++;
   }

   if (SpecRetestExpiryBars > 0 && specArmedRetest != "NONE" && specBarsSinceArm > SpecRetestExpiryBars)
   {
      specArmedRetest = "NONE";
      specBarsSinceArm = 0;
   }

   if (specTouchFiredThisBar)
   {
      specArmedRetest = "NONE";
      specBarsSinceArm = 0;
   }
}

// Checks the retest touch for bar `i` (the "current"/forming bar at that point
// in history) and plots an arrow if it fires. Cooldown/dedupe use the bar's
// own timestamp (Time[i]), not wall-clock time, so historical replay lines up
// with how Pine's `time`-based cooldown actually behaved.
void CheckTouchAndFire(int i)
{
   bool inCooldown = (AlertCooldownMinutes > 0 && lastAlertBarTime > 0 &&
                      (Time[i] - lastAlertBarTime) < AlertCooldownMinutes * 60);

   if (specTouchFiredThisBar || inCooldown || specFiredGeneration == specArmGeneration)
      return;

   double arrowOffset = 10 * Point();
   if (specArmedRetest == "BULL")
   {
      bool touched = (Low[i] <= specTop);
      bool valid = SpecEntryOnTouch ? touched : (touched && Close[i] >= specTop);
      if (valid)
      {
         longSignalBuf[i] = Low[i] - arrowOffset;
         FireSignal(i, "buy");
      }
   }
   else if (specArmedRetest == "BEAR")
   {
      bool touched = (High[i] >= specBot);
      bool valid = SpecEntryOnTouch ? touched : (touched && Close[i] <= specBot);
      if (valid)
      {
         shortSignalBuf[i] = High[i] + arrowOffset;
         FireSignal(i, "sell");
      }
   }
}

void FireSignal(int i, string side)
{
   specTouchFiredThisBar = true;
   specFiredGeneration = specArmGeneration;
   lastAlertBarTime = Time[i];

   // Only alert for the live bar once the initial history backfill has
   // finished - otherwise attaching the indicator would replay every past
   // signal as a popup/notification.
   if (EnableAlerts && historyProcessed && i == 0)
   {
      string msg = StringFormat("%s %s Spec v2 %s signal @ %s", Symbol(), EnumToString((ENUM_TIMEFRAMES) Period()), side, DoubleToString(Close[i], Digits));
      Alert(msg);
      SendNotification(msg);
   }
}

int start()
{
   int counted = IndicatorCounted();
   int limit = Bars - counted - 1;
   if (limit < 0)
      limit = 0;
   // Only the first (counted==0) pass can span the whole chart history - cap it,
   // same as the EA's HistoryBarsToScan, since replaying 7 iMA() calls across
   // every bar ever loaded is what triggers MT4's "indicator too slow" warning.
   if (counted == 0 && HistoryBarsToScan > 0)
      limit = MathMin(limit, HistoryBarsToScan);

   for (int i = limit; i >= 0; i--)
   {
      ema1Buf[i] = iMA(NULL, 0, Ema1Len, 0, MODE_EMA, PRICE_CLOSE, i);
      ema2Buf[i] = iMA(NULL, 0, Ema2Len, 0, MODE_EMA, PRICE_CLOSE, i);
      ema3Buf[i] = iMA(NULL, 0, Ema3Len, 0, MODE_EMA, PRICE_CLOSE, i);
      ema4Buf[i] = iMA(NULL, 0, Ema4Len, 0, MODE_EMA, PRICE_CLOSE, i);
      ema5Buf[i] = iMA(NULL, 0, Ema5Len, 0, MODE_EMA, PRICE_CLOSE, i);
      anchorHighBuf[i]  = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH, i);
      anchorCloseBuf[i] = iMA(NULL, 0, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE, i);
      longSignalBuf[i] = EMPTY_VALUE;
      shortSignalBuf[i] = EMPTY_VALUE;

      // Bar i+1 just closed relative to "current" bar i - same forward-in-time
      // replay the live EA does one bar at a time via OnTick()'s new-bar check.
      if (i + 1 < Bars && Time[i + 1] != lastConfirmedBarTime)
      {
         ProcessConfirmedBar(i + 1);
         lastConfirmedBarTime = Time[i + 1];
         specTouchFiredThisBar = false;
      }

      CheckTouchAndFire(i);
   }

   historyProcessed = true;
   return (0);
}
