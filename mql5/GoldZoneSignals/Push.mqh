//+------------------------------------------------------------------+
//|                                        GoldZoneSignals/Push.mqh |
//|  Pushes to the MT5 phone app go through a queue, so the EA never |
//|  sends more than MT5 allows: 255 characters each, 2 a second and |
//|  10 in any 60 seconds. OnTimer calls PushPump once a second.     |
//+------------------------------------------------------------------+
// Uses InpPush and g_tester from the main file.

#define PUSH_MAX_LEN    255     // characters in one push
#define PUSH_QUEUE_MAX  50      // pushes waiting; past this the oldest is dropped
#define PUSH_RING       10      // pushes allowed in any 60 seconds
#define PUSH_WINDOW_MS  60000   // those 60 seconds
#define PUSH_PER_SECOND 2       // pushes allowed in any second
#define PUSH_TRIES      3       // tries for a push that fails to send, before it's dropped
#define PUSH_STALE_MS   600000  // a push still waiting after 10 minutes is dropped, not sent late

string g_pushQueue[];             // waiting pushes, oldest first
ulong  g_pushAt[];                // GetTickCount64() when each waiting push was queued
int    g_pushTries = 0;           // failed tries of the oldest waiting push
ulong  g_pushSent[PUSH_RING];     // GetTickCount64() of the last 10 tries to send (0 = free)
int    g_pushNext = 0;            // where the next try goes in the ring
bool   g_pushOffTold = false;     // the "push is off" explanation is printed once per session

// Only a demo account counts as DEMO; everything else (contest included) is treated as REAL.
bool AccountIsDemo() { return AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO; }

// "87654321 MetaQuotes-Demo (DEMO)"
string AccountLabel()
{
   return StringFormat("%I64d %s (%s)", AccountInfoInteger(ACCOUNT_LOGIN), AccountInfoString(ACCOUNT_SERVER),
                       AccountIsDemo() ? "DEMO" : "REAL");
}

// Says once per session, in the Experts log, why pushes aren't sent.
void PushTellOff(string why)
{
   if(g_pushOffTold) return;
   g_pushOffTold = true;
   Print("Pushes to the phone are not sent: ", why);
}

// False when MT5 can't push to a phone.
bool PushAllowed()
{
   if(!TerminalInfoInteger(TERMINAL_NOTIFICATIONS_ENABLED))
   {
      PushTellOff("push notifications are turned off in MT5. Tick \"Enable Push Notifications\" in "
                  "Tools > Options > Notifications.");
      return false;
   }
   if(!TerminalInfoInteger(TERMINAL_MQID))
   {
      PushTellOff("MT5 has no MetaQuotes ID. Paste the ID from the phone app's Settings > Messages in "
                  "Tools > Options > Notifications.");
      return false;
   }
   return true;
}

void PushDropFirst()
{
   int n = ArraySize(g_pushQueue);
   for(int k = 0; k < n - 1; k++)
   {
      g_pushQueue[k] = g_pushQueue[k + 1];
      g_pushAt[k] = g_pushAt[k + 1];
   }
   ArrayResize(g_pushQueue, MathMax(n - 1, 0));
   ArrayResize(g_pushAt, MathMax(n - 1, 0));
   g_pushTries = 0;
}

void PushClear()
{
   ArrayResize(g_pushQueue, 0);
   ArrayResize(g_pushAt, 0);
   g_pushTries = 0;
}

// Every call to SendNotification counts toward MT5's limits, sent or not.
void PushRecordTry(ulong now)
{
   g_pushSent[g_pushNext] = now;
   g_pushNext = (g_pushNext + 1) % PUSH_RING;
}

// Queues one push, cut to 255 characters. In the Strategy Tester it prints instead.
void PushQueue(const string text)
{
   string msg = StringSubstr(text, 0, PUSH_MAX_LEN);
   if(g_tester) { Print("Push: ", msg); return; }
   if(!InpPush || msg == "" || !PushAllowed()) return;

   if(ArraySize(g_pushQueue) >= PUSH_QUEUE_MAX)
   {
      Print("Push dropped, too many waiting: ", g_pushQueue[0]);
      PushDropFirst();
   }
   int n = ArraySize(g_pushQueue);
   ArrayResize(g_pushQueue, n + 1);
   ArrayResize(g_pushAt, n + 1);
   g_pushQueue[n] = msg;
   g_pushAt[n] = GetTickCount64();
}

// Sends the oldest waiting push, only if fewer than 10 went out in the last 60 seconds (and fewer than 2 in the
// last second). At most one per call.
void PushPump()
{
   if(ArraySize(g_pushQueue) == 0) return;
   if(!PushAllowed()) { PushClear(); return; }   // turned off while pushes were waiting

   ulong now = GetTickCount64();
   while(ArraySize(g_pushQueue) > 0 && now - g_pushAt[0] > PUSH_STALE_MS)
   {
      Print("Push dropped, still waiting after 10 minutes: ", g_pushQueue[0]);
      PushDropFirst();
   }
   if(ArraySize(g_pushQueue) == 0) return;
   if(!TerminalInfoInteger(TERMINAL_CONNECTED)) return;   // keep them until MT5 is back online

   int lastMinute = 0, lastSecond = 0;
   for(int k = 0; k < PUSH_RING; k++)
   {
      if(g_pushSent[k] == 0) continue;
      ulong age = now - g_pushSent[k];
      if(age < PUSH_WINDOW_MS) lastMinute++;
      if(age < 1000) lastSecond++;
   }
   if(lastMinute >= PUSH_RING || lastSecond >= PUSH_PER_SECOND) return;

   ResetLastError();
   bool sent = SendNotification(g_pushQueue[0]);
   int err = sent ? 0 : GetLastError();
   PushRecordTry(now);
   if(sent) { PushDropFirst(); return; }

   if(err == ERR_NOTIFICATION_TOO_FREQUENT) return;   // MT5's own count says wait (another EA may push too): retry
   if(err == ERR_NOTIFICATION_WRONG_SETTINGS)
   {
      PushTellOff("check \"Enable Push Notifications\" and the MetaQuotes ID in Tools > Options > Notifications.");
      PushClear();
      return;
   }
   g_pushTries++;
   if(g_pushTries < PUSH_TRIES) return;   // try again next second
   PrintFormat("Push not sent after %d tries (error %d): %s", g_pushTries, err, g_pushQueue[0]);
   PushDropFirst();
}
//+------------------------------------------------------------------+
