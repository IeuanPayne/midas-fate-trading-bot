#property description "Ports the PB-EMA '200 Channel Retest (Spec v2)' signal logic to MT5 and forwards fires to the existing Python webhook receiver (trading_bot/tradingview_webhook.py) via WebRequest, so execution/risk/multi-account logic stays unchanged."

input string WebhookUrl           = "http://127.0.0.1:8080/tradingview/webhook"; // must be added under Tools > Options > Expert Advisors > allowed WebRequest URLs
input string WebhookSecret        = "";                                         // must match TV_WEBHOOK_SECRET
input string StrategyId           = "pb-ema-mt5";
input int    AnchorEmaLen         = 200;
input double SpecMinConfirmPips   = 65.0;
input double BiasChangeMinPips    = 50.0; // close must be this far beyond the channel to flip the bias
input double SpecPipSize          = 0.1;
input bool   SpecEntryOnTouch     = true;
input int    SpecRetestExpiryBars = 0;   // 0 = off
input int    AlertCooldownMinutes = 30;  // 0 = off

string   specLastOuterState  = "IN_CHANNEL";
string   specArmedRetest     = "NONE";
int      specBarsSinceArm    = 0;
double   specTop             = 0.0;
double   specBot             = 0.0;
double   specMinConfirmDist  = 0.0;
double   biasChangeMinDist   = 0.0;
// Identifies the current arm cycle so a signal can fire at most once per cycle,
// same generation-counter fix applied to the Pine script version of this logic.
int      specArmGeneration   = 0;
int      specFiredGeneration = -1;
bool     specTouchFiredThisBar = false;
datetime lastBarTime          = 0;
datetime lastAlertTime         = 0;

int anchorHighHandle  = INVALID_HANDLE;
int anchorCloseHandle = INVALID_HANDLE;

int OnInit()
{
   specMinConfirmDist = SpecMinConfirmPips * SpecPipSize;
   biasChangeMinDist = BiasChangeMinPips * SpecPipSize;

   anchorHighHandle = iMA(_Symbol, PERIOD_CURRENT, AnchorEmaLen, 0, MODE_EMA, PRICE_HIGH);
   anchorCloseHandle = iMA(_Symbol, PERIOD_CURRENT, AnchorEmaLen, 0, MODE_EMA, PRICE_CLOSE);
   if (anchorHighHandle == INVALID_HANDLE || anchorCloseHandle == INVALID_HANDLE)
   {
      Print("PB-EMA MT5 bridge: failed to create anchor EMA indicator handles");
      return (INIT_FAILED);
   }
   return (INIT_SUCCEEDED);
}

void OnDeinit(const int reason)
{
   if (anchorHighHandle != INVALID_HANDLE)
      IndicatorRelease(anchorHighHandle);
   if (anchorCloseHandle != INVALID_HANDLE)
      IndicatorRelease(anchorCloseHandle);
}

void OnTick()
{
   datetime curBarTime = iTime(_Symbol, PERIOD_CURRENT, 0);
   if (curBarTime != lastBarTime)
   {
      // Bar[1] just closed (bar[0] is the newly forming one) - this is the MT5
      // equivalent of Pine's `if barstate.isconfirmed` block.
      ProcessConfirmedBar();
      lastBarTime = curBarTime;
      specTouchFiredThisBar = false;
   }

   bool inCooldown = (AlertCooldownMinutes > 0 && lastAlertTime > 0 &&
                      (TimeCurrent() - lastAlertTime) < AlertCooldownMinutes * 60);
   CheckTouchAndFire(inCooldown);
}

bool GetAnchorValues(int shift, double &anchorHigh, double &anchorClose)
{
   double highBuf[];
   double closeBuf[];
   ArraySetAsSeries(highBuf, true);
   ArraySetAsSeries(closeBuf, true);
   if (CopyBuffer(anchorHighHandle, 0, shift, 1, highBuf) <= 0)
      return (false);
   if (CopyBuffer(anchorCloseHandle, 0, shift, 1, closeBuf) <= 0)
      return (false);
   anchorHigh = highBuf[0];
   anchorClose = closeBuf[0];
   return (true);
}

void ProcessConfirmedBar()
{
   double anchorHigh, anchorClose;
   if (!GetAnchorValues(1, anchorHigh, anchorClose))
      return;
   specTop = MathMax(anchorHigh, anchorClose);
   specBot = MathMin(anchorHigh, anchorClose);

   double closePrev = iClose(_Symbol, PERIOD_CURRENT, 1);
   double highPrev  = iHigh(_Symbol, PERIOD_CURRENT, 1);
   double lowPrev   = iLow(_Symbol, PERIOD_CURRENT, 1);

   // Bias only flips once a bar closes BiasChangeMinPips beyond the channel,
   // not merely beyond it - this is separate from specMinConfirmDist below,
   // which gates the later breakout-confirm step once already armed.
   string specState = "IN_CHANNEL";
   if (closePrev > specTop + biasChangeMinDist)
      specState = "ABOVE";
   else if (closePrev < specBot - biasChangeMinDist)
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
      // Require a bar to have passed since arming so the same candle can't both arm and confirm.
      if (specBarsSinceArm >= 1 && highPrev >= specTop + specMinConfirmDist)
         specArmedRetest = "BULL";
      specBarsSinceArm++;
   }
   else if (specArmedRetest == "PENDING_BEAR")
   {
      if (specBarsSinceArm >= 1 && lowPrev <= specBot - specMinConfirmDist)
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

   // Disarm the cycle that just fired now its bar has closed, so the next candle
   // can't re-touch the same already-consumed retest zone.
   if (specTouchFiredThisBar)
   {
      specArmedRetest = "NONE";
      specBarsSinceArm = 0;
   }
}

void CheckTouchAndFire(bool inCooldown)
{
   if (specTouchFiredThisBar || inCooldown || specFiredGeneration == specArmGeneration)
      return;

   double lowCur   = iLow(_Symbol, PERIOD_CURRENT, 0);
   double highCur  = iHigh(_Symbol, PERIOD_CURRENT, 0);
   double closeCur = iClose(_Symbol, PERIOD_CURRENT, 0);

   if (specArmedRetest == "BULL")
   {
      bool touched = (lowCur <= specTop);
      bool valid = SpecEntryOnTouch ? touched : (touched && closeCur >= specTop);
      if (valid)
         FireSignal("buy");
   }
   else if (specArmedRetest == "BEAR")
   {
      bool touched = (highCur >= specBot);
      bool valid = SpecEntryOnTouch ? touched : (touched && closeCur <= specBot);
      if (valid)
         FireSignal("sell");
   }
}

void FireSignal(string side)
{
   specTouchFiredThisBar = true;
   specFiredGeneration = specArmGeneration;
   lastAlertTime = TimeCurrent();
   SendWebhook(side);
}

void SendWebhook(string side)
{
   string tf = IntegerToString(PeriodSeconds(PERIOD_CURRENT) / 60); // matches TradingView's raw {{interval}} format; the receiver normalizes both the same way
   string signalId = StringFormat("%s-%s-%d-%s", _Symbol, tf, (int) TimeCurrent(), side);
   double price = (side == "buy") ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);

   string json = StringFormat(
      "{\"secret\":\"%s\",\"strategy_id\":\"%s\",\"signal_id\":\"%s\",\"symbol\":\"%s\",\"timeframe\":\"%s\",\"side\":\"%s\",\"price\":\"%.5f\",\"timestamp\":\"%d\"}",
      WebhookSecret, StrategyId, signalId, _Symbol, tf, side, price, (int) TimeCurrent());

   char data[];
   int len = StringToCharArray(json, data, 0, WHOLE_ARRAY, CP_UTF8) - 1;
   ArrayResize(data, len);
   char result[];
   string resultHeaders;

   ResetLastError();
   int httpStatus = WebRequest("POST", WebhookUrl, "Content-Type: application/json\r\n", 5000, data, result, resultHeaders);
   if (httpStatus == -1)
      Print("PB-EMA MT5 bridge: WebRequest failed, error ", GetLastError(),
            " - add ", WebhookUrl, " under Tools > Options > Expert Advisors > allowed WebRequest URLs");
   else
      Print("PB-EMA MT5 bridge: sent side=", side, " signal_id=", signalId, " http_status=", httpStatus);
}
