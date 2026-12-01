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

string g_pushQueue[];             // waiting pushes, oldest first
ulong  g_pushSent[PUSH_RING];     // GetTickCount64() of the last 10 sends (0 = free)
int    g_pushNext = 0;            // where the next send time goes in the ring
bool   g_pushOffTold = false;     // the "push is off" explanation is printed once per session

// "87654321 MetaQuotes-Demo (DEMO)"
string AccountLabel()
{
   bool demo = AccountInfoInteger(ACCOUNT_TRADE_MODE) == ACCOUNT_TRADE_MODE_DEMO;
   return StringFormat("%I64d %s (%s)", AccountInfoInteger(ACCOUNT_LOGIN), AccountInfoString(ACCOUNT_SERVER),
                       demo ? "DEMO" : "REAL");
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
   for(int k = 0; k < n - 1; k++) g_pushQueue[k] = g_pushQueue[k + 1];
   ArrayResize(g_pushQueue, MathMax(n - 1, 0));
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
   g_pushQueue[n] = msg;
}

// Sends the oldest waiting push, only if fewer than 10 went out in the last 60 seconds (and fewer than 2 in the
// last second). At most one per call.
void PushPump()
{
   if(ArraySize(g_pushQueue) == 0) return;
   if(!PushAllowed()) { ArrayResize(g_pushQueue, 0); return; }   // turned off while pushes were waiting
   if(!TerminalInfoInteger(TERMINAL_CONNECTED)) return;           // keep them until MT5 is back online

   ulong now = GetTickCount64();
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
   if(SendNotification(g_pushQueue[0]))
   {
      g_pushSent[g_pushNext] = now;
      g_pushNext = (g_pushNext + 1) % PUSH_RING;
      PushDropFirst();
      return;
   }
   int err = GetLastError();
   if(err == ERR_NOTIFICATION_TOO_FREQUENT) return;   // MT5's own count says wait (another EA may push too): retry
   if(err == ERR_NOTIFICATION_WRONG_SETTINGS)
   {
      PushTellOff("check \"Enable Push Notifications\" and the MetaQuotes ID in Tools > Options > Notifications.");
      ArrayResize(g_pushQueue, 0);
      return;
   }
   PrintFormat("Push not sent (error %d): %s", err, g_pushQueue[0]);
   PushDropFirst();
}
//+------------------------------------------------------------------+
