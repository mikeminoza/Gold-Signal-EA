//+------------------------------------------------------------------+
//|                                              GoldZoneSignals.mq5 |
//|  Gold signals in the Telegram group's style: a supply/demand     |
//|  zone retest confirmed by an engulfing or rejection candle,      |
//|  during the New York open. With the chart's Auto trade switch ON |
//|  it also trades its own signals, within the limits it is given.  |
//+------------------------------------------------------------------+
#property copyright "mike"
#property version   "1.00"
#property description "Gives XAUUSD signals the way the group trades them: supply/demand zones (RBR, DBR, DBD, RBD)"
#property description "and flipped zones (SBR, RBS), entered on a retest with an engulfing or rejection candle,"
#property description "12:00-15:30 UTC. Posts follow-ups (close half, close all, SL hit). Trades them only when the"
#property description "chart's Auto trade button is ON (OFF by default; a live account asks once to confirm)."

// How the group trades, from its own "Reason Buy/Sell Setup" posts and 427 signals (Sep 2025 - Nov 2026):
//  - Zones: Rally-Base-Rally / Drop-Base-Rally demand, Drop-Base-Drop / Rally-Base-Drop supply, on M30/H1/H4.
//  - A broken zone flips: support becomes resistance (SBR), resistance becomes support (RBS).
//  - Entry: price retests a zone and an engulfing or rejection candle (M15/M30) confirms it, with the structure.
//  - Timing: 94% of signals are posted 12:00-15:30 UTC (New York open), Monday to Friday.
//  - Format since Aug 2026: "Gold buy now @ P-(P-10)", SL $2 beyond the range, "TP: Open", then
//    "+120pips running, close half" and "close all" follow-ups. 1 pip = $0.10 in the group's counting.

input group "Zones (supply and demand)"
input bool   InpZonesM30    = true;  // Find zones on M30
input bool   InpZonesH1     = true;  // Find zones on H1
input bool   InpZonesH4     = true;  // Find zones on H4
input int    InpZoneBars    = 150;   // Bars scanned for zones, per timeframe
input int    InpMaxBase     = 3;     // Most candles in a base
input double InpLegBodyPct  = 60;    // Rally/drop candle: body at least this % of its range
input double InpLegATR      = 1.0;   // Rally/drop candle: range at least this x ATR(14)
input double InpBaseBodyPct = 50;    // Base candle: body at most this % of its range
input double InpMaxZoneATR  = 1.5;   // Skip zones taller than this x ATR(14)
input bool   InpFlips       = true;  // Broken zones flip (support becomes resistance, and back)

input group "Entry trigger"
input ENUM_TIMEFRAMES InpTriggerTF   = PERIOD_M15; // Confirmation candle timeframe
input bool   InpEngulfing   = true;  // Engulfing candle at the zone
input bool   InpRejection   = true;  // Rejection wick (pin bar) at the zone
input double InpWickBody    = 2.0;   // Rejection: wick at least this x body
input double InpMaxChase    = 4.0;   // Skip if the candle closed more than this $ past the zone
input bool   InpStructure   = true;  // Only signal in the direction of the market structure
input ENUM_TIMEFRAMES InpStructureTF = PERIOD_H1;  // Market structure timeframe

input group "Session (UTC; the group posts 12:00-15:30 UTC)"
input int    InpStartUTC    = 12;    // Start hour, UTC
input int    InpStartMin    = 0;     // Start minute
input int    InpEndUTC      = 15;    // End hour, UTC
input int    InpEndMin      = 30;    // End minute
input int    InpCloseUTC    = 17;    // "Close now" for signals still open at this hour, UTC (-1 = never)
input int    InpTesterGMT   = 2;     // Strategy Tester only: broker's GMT offset in winter
input bool   InpTesterUSDST = true;  // Strategy Tester only: broker adds an hour in US summer time

input group "Signal (the group's format)"
input double InpEntryWidth  = 10.0;  // Entry range width, $ (the group: 10 since Aug 2026)
input double InpSLBeyond    = 2.0;   // SL beyond the far end of the range, $
input double InpHalfAt      = 12.0;  // "Close half, SL to entry" at this profit, $ (0 = off)
input double InpCloseAt     = 25.0;  // "Close all" at this profit, $ (0 = off)
input bool   InpShowTPs     = false; // Write TP1/TP2 (the half and close levels) instead of "TP: Open"

input group "Limits"
input int    InpMaxPerDay   = 3;     // Most signals per day
input int    InpMaxOpen     = 2;     // Most signals running at once
input int    InpGapMinutes  = 30;    // Least minutes between two signals

input group "Alerts"
input bool   InpPopup       = true;  // Pop-up alert in MT5
input bool   InpPush        = true;  // Push to the MT5 phone app (needs your MetaQuotes ID in Options)
input string InpTgToken     = "";    // Telegram bot token (blank = off)
input string InpTgChat      = "";    // Telegram chat id for the bot to message
input bool   InpDraw        = true;  // Draw zones and signals on the chart
input string InpCsv         = "GoldZoneSignals.csv"; // Signal log in the Common\Files folder ("" = off)

input group "Auto trade (button on the chart)"
input long   InpMagic         = 26120101; // Magic number of the EA's trades
input double InpRiskPct       = 1.0;      // Risk per trade, % of the balance lost at the SL
input double InpMaxLot        = 0.10;     // Largest lot
input double InpMinLotCeilPct = 2.0;      // Minimum lot only if it risks at most this % of the balance
input double InpMaxSpread     = 0.60;     // Largest spread to open at, $
input int    InpMaxTrades     = 2;        // Most EA trades open at once (1 on a netting account)
input int    InpMaxTradesDay  = 3;        // Most EA trades a day (UTC)
input double InpDailyStopPct  = 3.0;      // Daily stop: no new trades once today's closed loss is this % of the balance
input int    InpSlippage      = 30;       // Most slippage, points

struct Zone
{
   ENUM_TIMEFRAMES tf;
   datetime born;     // open time of the first base candle
   datetime since;    // usable from: after the leg out closed, or after the flip
   double   lo, hi;
   int      dir;      // +1 demand (buy), -1 supply (sell)
   string   kind;     // RBR, DBR, DBD, RBD, SBR, RBS
   bool     flipped;
};

struct Signal         // a signal being followed, for follow-ups and its result
{
   long     id;
   int      dir;
   double   entry, sl, risk;
   bool     half;
   double   banked;   // $ locked in by the half close
   double   best, worst;
   datetime closeAtUtc;
   bool     traded;   // Auto trade opened a trade for it: the trade's own pushes replace its follow-ups
};

Zone     g_zones[];
Signal   g_open[];
datetime g_lastTrigger = 0;
datetime g_zoneBar[3];
bool     g_tester = false;
int      g_bias = 0;
int      g_day = -1;
int      g_dayCount = 0;
datetime g_lastSignalUtc = 0;
int      g_lastSignalDir = 0;   // the last signal: +1 buy, -1 sell (for the panel)
string   g_check = "";          // what the last check in the session found: the signal, or why there was none
datetime g_checkUtc = 0;        // when that check ran, UTC (0 = none since the EA started)
string   g_csv = "";

const ENUM_TIMEFRAMES ZONE_TFS[3] = {PERIOD_M30, PERIOD_H1, PERIOD_H4};

#include <Trade\Trade.mqh>
#define CHOICE_ME "zone"   // this EA in the Gold Signals app's "Which EA trades" switch
#include "GoldZoneSignals\\Choice.mqh"
#include "GoldZoneSignals\\Push.mqh"
#include "GoldZoneSignals\\Trade.mqh"
#include "GoldZoneSignals\\Panel.mqh"
#include "GoldZoneSignals\\Status.mqh"

bool     g_startupDue = false;   // the start-up push waits until MT5 is logged in and connected
long     g_startupLogin = 0;     // the account the start-up push was last sent for

//+------------------------------------------------------------------+
int OnInit()
{
   if(InpZoneBars < 30 || InpMaxBase < 1 || InpLegATR <= 0 || InpEntryWidth < 0 || InpSLBeyond <= 0 ||
      InpMaxPerDay < 1 || InpMaxOpen < 1 || InpStartUTC < 0 || InpStartUTC > 23 || InpEndUTC < 0 || InpEndUTC > 23)
   {
      Print("Invalid inputs: check the zone bars, base size, entry width, SL, limits and session hours");
      return INIT_PARAMETERS_INCORRECT;
   }
   if(!InpZonesM30 && !InpZonesH1 && !InpZonesH4)
   {
      Print("Turn on at least one zone timeframe");
      return INIT_PARAMETERS_INCORRECT;
   }
   if(InpMagic <= 0)
   {
      Print("Invalid input: the Auto trade magic number must be above 0. Trades placed by hand have magic 0, so the EA "
            "would manage and close them as its own.");
      return INIT_PARAMETERS_INCORRECT;
   }
   if(StringFind(_Symbol, "XAU") < 0 && StringFind(_Symbol, "GOLD") < 0)
      PrintFormat("Warning: made for XAUUSD but attached to %s", _Symbol);

   g_tester = (bool)MQLInfoInteger(MQL_TESTER);
   g_csv = InpCsv == "" ? "" : (g_tester ? "Tester_" + InpCsv : InpCsv);
   if(g_tester && g_csv != "" && !MQLInfoInteger(MQL_OPTIMIZATION))
      FileDelete(g_csv, FILE_COMMON);   // each test run starts a fresh log

   ArrayInitialize(g_zoneBar, 0);
   // Wait for a fresh candle so attaching mid-candle never gives a stale signal
   g_lastTrigger = iTime(_Symbol, InpTriggerTF, 0);
   PrintFormat("Gold Zone Signals ready on %s. Signals %02d:%02d-%02d:%02d UTC, trigger %s, log %s",
               _Symbol, InpStartUTC, InpStartMin, InpEndUTC, InpEndMin, TfName(InpTriggerTF),
               g_csv == "" ? "off" : "Common\\Files\\" + g_csv);

   if(!EventSetTimer(1))   // sends queued pushes
      PrintFormat("Couldn't start the 1-second timer (error %d): pushes won't be sent", GetLastError());
   AutoChoiceTimer();   // the app's choice before the first push, panel and status
   if(!g_tester)
      StartupPush();
   PanelCreate();
   PanelUpdate();
   StatusWrite();   // the status file for the Gold Signals app (not in the tester)
   return INIT_SUCCEEDED;
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   PanelDelete();
   ObjectsDeleteAll(0, "GZS_");
   Comment("");
}

void OnTimer()
{
   AutoChoiceTimer();   // the app's choice first: it decides whether this EA may trade
   if(g_startupDue) StartupPush();
   AutoManage();
   PushPump();
   PanelUpdate();
   StatusTimer();   // rewrites the app's status file every 10 seconds
}

void OnTick()
{
   AutoManage();
   FollowOpenSignals();

   datetime bar = iTime(_Symbol, InpTriggerTF, 0);
   if(bar == 0 || bar == g_lastTrigger)
      return;
   g_lastTrigger = bar;

   if(ZoneBarsChanged())
   {
      if(!RebuildZones())
         ArrayInitialize(g_zoneBar, 0);   // history not loaded yet: try again next candle
      DrawZones();
   }
   g_bias = StructureBias();
   CheckForSignal();
   PanelUpdate();
}

void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request, const MqlTradeResult &result)
{
   AutoOnTransaction(trans);
}

void OnChartEvent(const int id, const long &lparam, const double &dparam, const string &sparam)
{
   PanelOnChartEvent(id, sparam);   // the Auto trade button
}

//+------------------------------------------------------------------+
//| Time                                                             |
//+------------------------------------------------------------------+
bool UsSummerTime(datetime t)
{
   MqlDateTime d;
   TimeToStruct(t, d);
   if(d.mon < 3 || d.mon > 11) return false;
   if(d.mon > 3 && d.mon < 11) return true;
   MqlDateTime f = d;
   f.day = 1; f.hour = 0; f.min = 0; f.sec = 0;
   MqlDateTime fd;
   TimeToStruct(StructToTime(f), fd);
   int firstSunday = 1 + (7 - fd.day_of_week) % 7;
   if(d.mon == 3) return d.day >= firstSunday + 7;   // from the second Sunday of March
   return d.day < firstSunday;                       // until the first Sunday of November
}

// Server time minus UTC, in seconds. TimeGMT() is wrong in the Strategy Tester, so it uses the inputs there.
int GmtOffset()
{
   if(g_tester)
      return (InpTesterGMT + (InpTesterUSDST && UsSummerTime(TimeCurrent()) ? 1 : 0)) * 3600;
   int off = (int)(TimeTradeServer() - TimeGMT());
   return (int)MathRound(off / 1800.0) * 1800;
}

datetime UtcNow() { return g_tester ? TimeCurrent() - GmtOffset() : TimeGMT(); }

bool InSession(datetime utc)
{
   MqlDateTime d;
   TimeToStruct(utc, d);
   if(d.day_of_week == 0 || d.day_of_week == 6) return false;
   int m = d.hour * 60 + d.min;
   return m >= InpStartUTC * 60 + InpStartMin && m <= InpEndUTC * 60 + InpEndMin;
}

string Stamp(datetime t)
{
   string s = TimeToString(t, TIME_DATE | TIME_MINUTES);
   StringReplace(s, ".", "-");
   return s;
}

string TfName(ENUM_TIMEFRAMES tf) { return StringSubstr(EnumToString(tf), 7); }

// This PC's clock minus UTC, in seconds (0 in the Strategy Tester, whose local time is the server's)
int LocalOffset()
{
   if(g_tester) return 0;
   return (int)MathRound((TimeLocal() - TimeGMT()) / 1800.0) * 1800;
}

// "20:00": a UTC hour and minute on this PC's clock
string LocalHm(int hour, int minute)
{
   int m = ((hour * 60 + minute + LocalOffset() / 60) % 1440 + 1440) % 1440;
   return StringFormat("%02d:%02d", m / 60, m % 60);
}

//+------------------------------------------------------------------+
//| Zones                                                            |
//+------------------------------------------------------------------+
double AtrBefore(const MqlRates &r[], int i, int period = 14)
{
   if(i < period + 1) return 0;
   double sum = 0;
   for(int k = i - period; k < i; k++)
      sum += MathMax(r[k].high, r[k - 1].close) - MathMin(r[k].low, r[k - 1].close);
   return sum / period;
}

// +1 a strong bullish candle (a rally), -1 a strong bearish one (a drop), 0 neither
int LegDir(const MqlRates &r[], int i, double atr)
{
   double range = r[i].high - r[i].low;
   double body  = MathAbs(r[i].close - r[i].open);
   if(atr <= 0 || range < InpLegATR * atr || body < InpLegBodyPct / 100.0 * range) return 0;
   return r[i].close > r[i].open ? 1 : -1;
}

bool IsBase(const MqlRates &r[], int i)
{
   double range = r[i].high - r[i].low;
   return range <= 0 || MathAbs(r[i].close - r[i].open) <= InpBaseBodyPct / 100.0 * range;
}

bool ZoneBarsChanged()
{
   bool changed = false;
   for(int k = 0; k < 3; k++)
   {
      datetime t = iTime(_Symbol, ZONE_TFS[k], 0);
      if(t != g_zoneBar[k]) { g_zoneBar[k] = t; changed = true; }
   }
   return changed;
}

bool RebuildZones()
{
   ArrayResize(g_zones, 0);
   bool ok = true;
   if(InpZonesM30) ok = ScanZones(PERIOD_M30) && ok;
   if(InpZonesH1)  ok = ScanZones(PERIOD_H1)  && ok;
   if(InpZonesH4)  ok = ScanZones(PERIOD_H4)  && ok;
   return ok;
}

// Finds leg-base-leg patterns in closed candles, then replays later candles: a zone closed through flips once
// (support becomes resistance, or the reverse), and dies if closed through again.
bool ScanZones(ENUM_TIMEFRAMES tf)
{
   MqlRates r[];
   ArraySetAsSeries(r, false);
   int n = CopyRates(_Symbol, tf, 1, InpZoneBars + 20, r);   // closed candles, oldest first
   if(n < 40) return false;
   int secs = PeriodSeconds(tf);

   for(int i = 16; i < n - 2; i++)
   {
      double atr = AtrBefore(r, i);
      int legIn = LegDir(r, i, atr);
      if(legIn == 0) continue;

      for(int b = 1; b <= InpMaxBase && i + b + 1 < n; b++)
      {
         if(!IsBase(r, i + b)) break;
         int o = i + b + 1;
         int legOut = LegDir(r, o, atr);
         if(legOut == 0) continue;   // maybe one more base candle

         double baseHi = -DBL_MAX, baseLo = DBL_MAX, bodyHi = -DBL_MAX, bodyLo = DBL_MAX;
         for(int k = i + 1; k <= i + b; k++)
         {
            baseHi = MathMax(baseHi, r[k].high);
            baseLo = MathMin(baseLo, r[k].low);
            bodyHi = MathMax(bodyHi, MathMax(r[k].open, r[k].close));
            bodyLo = MathMin(bodyLo, MathMin(r[k].open, r[k].close));
         }
         Zone z;
         z.tf = tf;
         z.born = r[i + 1].time;
         z.since = r[o].time + secs;
         z.flipped = false;
         z.dir = legOut;
         if(legOut > 0)
         {
            if(r[o].close <= baseHi) break;   // the rally must leave the base
            z.lo = MathMin(baseLo, r[o].low);
            z.hi = bodyHi;
            z.kind = legIn > 0 ? "RBR" : "DBR";
         }
         else
         {
            if(r[o].close >= baseLo) break;   // the drop must leave the base
            z.hi = MathMax(baseHi, r[o].high);
            z.lo = bodyLo;
            z.kind = legIn < 0 ? "DBD" : "RBD";
         }
         if(z.hi - z.lo > InpMaxZoneATR * atr || z.hi <= z.lo) break;

         bool alive = true;
         for(int k = o + 1; k < n && alive; k++)
         {
            bool broken = (z.dir > 0 && r[k].close < z.lo) || (z.dir < 0 && r[k].close > z.hi);
            if(!broken) continue;
            if(InpFlips && !z.flipped)
            {
               z.flipped = true;
               z.dir = -z.dir;
               z.kind = z.dir < 0 ? "SBR" : "RBS";
               z.since = r[k].time + secs;
            }
            else
               alive = false;
         }
         if(alive)
         {
            int s = ArraySize(g_zones);
            ArrayResize(g_zones, s + 1);
            g_zones[s] = z;
         }
         break;
      }
   }
   return true;
}

string KindName(string kind)
{
   if(kind == "RBR") return "Rally-Base-Rally demand";
   if(kind == "DBR") return "Drop-Base-Rally demand";
   if(kind == "DBD") return "Drop-Base-Drop supply";
   if(kind == "RBD") return "Rally-Base-Drop supply";
   if(kind == "SBR") return "support-became-resistance (SBR)";
   if(kind == "RBS") return "resistance-became-support (RBS)";
   return kind;
}

//+------------------------------------------------------------------+
//| Market structure: the direction of the last break of a swing     |
//+------------------------------------------------------------------+
int StructureBias()
{
   MqlRates r[];
   ArraySetAsSeries(r, false);
   int n = CopyRates(_Symbol, InpStructureTF, 1, 300, r);
   if(n < 20) return 0;
   double swingHi = 0, swingLo = 0;
   bool haveHi = false, haveLo = false;
   int bias = 0;
   for(int i = 4; i < n; i++)
   {
      int s = i - 2;   // a swing is confirmed two candles later
      if(r[s].high > r[s - 1].high && r[s].high > r[s - 2].high && r[s].high >= r[s + 1].high && r[s].high >= r[s + 2].high)
      { swingHi = r[s].high; haveHi = true; }
      if(r[s].low < r[s - 1].low && r[s].low < r[s - 2].low && r[s].low <= r[s + 1].low && r[s].low <= r[s + 2].low)
      { swingLo = r[s].low; haveLo = true; }
      if(haveHi && r[i].close > swingHi) { bias = 1;  haveHi = false; }
      if(haveLo && r[i].close < swingLo) { bias = -1; haveLo = false; }
   }
   return bias;
}

string BiasName(int b) { return b > 0 ? "bullish" : (b < 0 ? "bearish" : "unclear"); }

//+------------------------------------------------------------------+
//| Signals                                                          |
//+------------------------------------------------------------------+
// Keeps what this candle's check found, for the panel, and prints it to the Experts tab (MT5 adds the PC's time).
void Checked(datetime utc, string what)
{
   g_check = what;
   g_checkUtc = utc;
   if(!g_tester || MQLInfoInteger(MQL_VISUAL_MODE))
      PrintFormat("%s UTC check: %s", TimeToString(utc, TIME_MINUTES), what);
}

// Runs once per trigger candle. In the session, every way out says why there was no signal (Checked).
void CheckForSignal()
{
   datetime utc = UtcNow();
   MqlDateTime d;
   TimeToStruct(utc, d);
   if(d.day_of_year != g_day) { g_day = d.day_of_year; g_dayCount = 0; }
   if(!InSession(utc)) return;
   if(g_dayCount >= InpMaxPerDay)
   {
      Checked(utc, StringFormat("no signal: %d of %d signals today already", g_dayCount, InpMaxPerDay));
      return;
   }
   if(ArraySize(g_open) >= InpMaxOpen)
   {
      Checked(utc, StringFormat("no signal: %d signals still running (at most %d)", ArraySize(g_open), InpMaxOpen));
      return;
   }
   if(g_lastSignalUtc > 0 && utc - g_lastSignalUtc < InpGapMinutes * 60)
   {
      Checked(utc, StringFormat("no signal: %d min since the last signal (waits %d)", (int)((utc - g_lastSignalUtc) / 60), InpGapMinutes));
      return;
   }

   MqlRates c[];
   ArraySetAsSeries(c, true);
   if(CopyRates(_Symbol, InpTriggerTF, 1, 2, c) != 2)   // c[0] the candle that just closed
   {
      Checked(utc, StringFormat("no signal: the %s candles aren't loaded yet", TfName(InpTriggerTF)));
      return;
   }

   int dir = 0;
   string pattern = "";
   double body0 = MathAbs(c[0].close - c[0].open), body1 = MathAbs(c[1].close - c[1].open);
   double range0 = c[0].high - c[0].low;
   if(InpEngulfing && body0 > body1)
   {
      if(c[1].close < c[1].open && c[0].close > c[0].open && c[0].close >= c[1].open && c[0].open <= c[1].close)
      { dir = 1; pattern = "bullish engulfing"; }
      else if(c[1].close > c[1].open && c[0].close < c[0].open && c[0].close <= c[1].open && c[0].open >= c[1].close)
      { dir = -1; pattern = "bearish engulfing"; }
   }
   if(dir == 0 && InpRejection && range0 > 0)
   {
      double b = MathMax(body0, range0 * 0.05);
      double lowerWick = MathMin(c[0].open, c[0].close) - c[0].low;
      double upperWick = c[0].high - MathMax(c[0].open, c[0].close);
      if(lowerWick >= InpWickBody * b && lowerWick >= 0.5 * range0)      { dir = 1;  pattern = "rejection wick"; }
      else if(upperWick >= InpWickBody * b && upperWick >= 0.5 * range0) { dir = -1; pattern = "rejection wick"; }
   }
   if(dir == 0)
   {
      Checked(utc, StringFormat("no signal: no engulfing or rejection candle on %s", TfName(InpTriggerTF)));
      return;
   }
   string side = dir > 0 ? "buy" : "sell";
   if(InpStructure && g_bias != 0 && g_bias != dir)
   {
      Checked(utc, StringFormat("no signal: %s %s, but %s structure is %s (%s only)", side, pattern,
                                TfName(InpStructureTF), BiasName(g_bias), g_bias > 0 ? "buys" : "sells"));
      return;
   }

   double touchLo = MathMin(c[0].low, c[1].low), touchHi = MathMax(c[0].high, c[1].high);
   int best = -1;
   int used = -1, fresh = -1, closest = -1;   // for the reason when there's no signal
   double nearDist = DBL_MAX;
   for(int i = 0; i < ArraySize(g_zones); i++)
   {
      Zone z = g_zones[i];
      if(z.dir != dir) continue;
      double dist = c[0].close > z.hi ? c[0].close - z.hi : (c[0].close < z.lo ? z.lo - c[0].close : 0);
      if(dist < nearDist) { nearDist = dist; closest = i; }
      bool retest = dir > 0 ? (touchLo <= z.hi && c[0].close >= z.lo && c[0].close - z.hi <= InpMaxChase)
                            : (touchHi >= z.lo && c[0].close <= z.hi && z.lo - c[0].close <= InpMaxChase);
      if(!retest) continue;
      if(z.since > c[1].time) { fresh = i; continue; }
      if(GlobalVariableCheck(ZoneKey(z))) { used = i; continue; }
      if(best < 0 || PeriodSeconds(z.tf) > PeriodSeconds(g_zones[best].tf) ||
         (z.tf == g_zones[best].tf && z.since > g_zones[best].since))
         best = i;
   }
   if(best < 0)
   {
      Checked(utc, NoZoneReason(side, pattern, dir, c[0].close, touchLo, touchHi, used, fresh, closest, nearDist));
      return;
   }

   Zone z = g_zones[best];
   int also = 0;   // other timeframes agreeing at the same spot
   for(int i = 0; i < ArraySize(g_zones); i++)
      if(i != best && g_zones[i].dir == dir && g_zones[i].tf != z.tf && g_zones[i].lo <= z.hi && g_zones[i].hi >= z.lo)
         also++;

   GlobalVariableSet(ZoneKey(z), (double)TimeCurrent());   // each zone gives one signal, even after a restart
   Checked(utc, StringFormat("%s signal: %s at the %s %s zone %s-%s", dir > 0 ? "BUY" : "SELL", pattern,
                             TfName(z.tf), z.kind, Px(z.lo), Px(z.hi)));
   Emit(dir, z, pattern, also);
}

// Why a trigger candle in the right direction gave no signal: the zone it reached is spent or too new, there's no
// zone of its side, or it wasn't at one (didn't reach it, or closed too far past it).
string NoZoneReason(string side, string pattern, int dir, double close, double touchLo, double touchHi,
                    int used, int fresh, int closest, double nearDist)
{
   string head = "no signal: " + side + " " + pattern;
   if(used >= 0)
      return StringFormat("%s at the %s %s zone %s-%s, but that zone already gave its signal", head,
                          TfName(g_zones[used].tf), g_zones[used].kind, Px(g_zones[used].lo), Px(g_zones[used].hi));
   if(fresh >= 0)
      return StringFormat("%s at the %s %s zone %s-%s, but that zone only just formed", head,
                          TfName(g_zones[fresh].tf), g_zones[fresh].kind, Px(g_zones[fresh].lo), Px(g_zones[fresh].hi));
   if(closest < 0)
      return StringFormat("%s, but there are no %s zones", head, side);

   Zone z = g_zones[closest];
   bool touched = dir > 0 ? touchLo <= z.hi : touchHi >= z.lo;
   bool past = dir > 0 ? close > z.hi : close < z.lo;   // closed on the signal's side of the zone
   if(touched && past)
      return StringFormat("%s touched the %s zone %s-%s but closed $%.1f past it (at most $%.1f)", head, side,
                          Px(z.lo), Px(z.hi), nearDist, InpMaxChase);
   return StringFormat("%s, not at a %s zone: closed $%.1f %s the nearest, %s-%s", head, side, nearDist,
                       close > z.hi ? "above" : "below", Px(z.lo), Px(z.hi));
}

string ZoneKey(const Zone &z)
{
   return StringFormat("GZS_%s_%d_%I64d_%d", _Symbol, PeriodSeconds(z.tf) / 60, (long)z.born, z.flipped ? 1 : 0);
}

string Px(double v) { return DoubleToString(v, 2); }

void Emit(int dir, const Zone &z, string pattern, int also)
{
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t)) return;
   double nearEdge = MathRound((dir > 0 ? t.ask : t.bid) * 10.0) / 10.0;
   double farEdge  = nearEdge - dir * InpEntryWidth;
   double sl       = farEdge - dir * InpSLBeyond;
   string side     = dir > 0 ? "buy" : "sell";

   string why = StringFormat("%s %s %s-%s retested, %s on %s, %s structure %s%s.",
                             TfName(z.tf), KindName(z.kind), Px(z.lo), Px(z.hi), pattern, TfName(InpTriggerTF),
                             TfName(InpStructureTF), BiasName(g_bias),
                             also > 0 ? StringFormat(", lines up with %d more zone%s", also, also > 1 ? "s" : "") : "");
   string tp = InpShowTPs && InpHalfAt > 0
               ? "TP1: " + Px(nearEdge + dir * InpHalfAt) + (InpCloseAt > 0 ? "\nTP2: " + Px(nearEdge + dir * InpCloseAt) : "")
               : "TP: Open";
   string text = StringFormat("Gold %s now @ %s-%s\n\nSL: %s\n%s\n\n** entry slowly\n** manage your risk\n\nWhy: %s\n(EA signal, not from the group)",
                              side, Px(nearEdge), Px(farEdge), Px(sl), tp, why);
   // The push's TP, the same as the long text's: "TP open", or "TP1 x TP2 y" when the TPs are shown
   string shortTp = InpShowTPs && InpHalfAt > 0
                    ? "TP1 " + Px(nearEdge + dir * InpHalfAt) + (InpCloseAt > 0 ? " TP2 " + Px(nearEdge + dir * InpCloseAt) : "")
                    : "TP open";
   string shortText = StringFormat("EA: Gold %s now @ %s-%s, SL %s, %s. %s %s + %s %s",
                                   side, Px(nearEdge), Px(farEdge), Px(sl), shortTp, TfName(z.tf), z.kind, TfName(InpTriggerTF), pattern);

   datetime utc = UtcNow();
   Signal s;
   s.id = (long)utc;
   s.dir = dir;
   s.entry = nearEdge;
   s.sl = sl;
   s.risk = MathAbs(nearEdge - sl);
   s.half = false;
   s.banked = 0;
   s.best = 0;
   s.worst = 0;
   s.closeAtUtc = 0;
   if(InpCloseUTC >= 0)
   {
      datetime dayStart = (datetime)((long)utc / 86400 * 86400);
      s.closeAtUtc = dayStart + InpCloseUTC * 3600;
      if(s.closeAtUtc <= utc) s.closeAtUtc += 86400;
   }
   // Trade first, for the best fill; its push waits until after the signal's own push. traded is also true when
   // another chart running the EA already traded this signal: that chart pushes its trade.
   string autoWhy = "", autoOpened = "";
   s.traded = AutoTrySignal(dir, nearEdge, sl, s.id, autoWhy, autoOpened);   // autoWhy is AUTO_OFF when the switch is off
   int k = ArraySize(g_open);
   ArrayResize(g_open, k + 1);
   g_open[k] = s;
   g_dayCount++;
   g_lastSignalUtc = utc;
   g_lastSignalDir = dir;

   Notify(text, shortText);
   if(autoOpened != "") PushQueue(autoOpened);
   else if(!s.traded && autoWhy != AUTO_OFF) PushQueue("Not traded: " + autoWhy);
   DrawSignal(dir, nearEdge, z);
   Log(StringFormat("signal,%I64d,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,,,,",
                    s.id, Stamp(utc), side, Px(nearEdge), Px(sl), TfName(z.tf), z.kind, Px(z.lo), Px(z.hi),
                    pattern, BiasName(g_bias)));
}

// Follows each open signal on every tick: SL hit, close half (SL to entry), close all, or close at the set hour.
// A signal Auto trade traded is still followed and logged, but pushes nothing: its trade's own pushes say what happened.
void FollowOpenSignals()
{
   int n = ArraySize(g_open);
   if(n == 0) return;
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t)) return;
   datetime utc = UtcNow();

   for(int i = n - 1; i >= 0; i--)
   {
      double px = g_open[i].dir > 0 ? t.bid : t.ask;
      double p = (px - g_open[i].entry) * g_open[i].dir;   // $ per ounce
      g_open[i].best = MathMax(g_open[i].best, p);
      g_open[i].worst = MathMin(g_open[i].worst, p);
      string side = g_open[i].dir > 0 ? "buy" : "sell";
      // The push's start, e.g. "Gold BUY @4180.50: "
      string head = StringFormat("Gold %s @%s: ", g_open[i].dir > 0 ? "BUY" : "SELL", Px(g_open[i].entry));

      if(!g_open[i].half && p <= -g_open[i].risk)
         Finish(i, -g_open[i].risk, "sl_hit", StringFormat("Gold %s from %s: SL hit (%s pips).", side, Px(g_open[i].entry), Pips(-g_open[i].risk)),
                head + StringFormat("SL hit (%s pips)", Pips(-g_open[i].risk)));
      else if(g_open[i].half && p <= 0)
         Finish(i, g_open[i].banked, "entry_after_half", StringFormat("Gold %s from %s: rest closed at entry after the half close (%s pips banked).",
                                                                       side, Px(g_open[i].entry), Pips(g_open[i].banked)),
                head + StringFormat("stopped at entry, %s pips banked", Pips(g_open[i].banked)));
      else if(InpCloseAt > 0 && p >= InpCloseAt)
         Finish(i, g_open[i].half ? g_open[i].banked + InpCloseAt / 2 : InpCloseAt, "target",
                StringFormat("%s pips running gold. Close all position now. (%s from %s)", Pips(InpCloseAt), side, Px(g_open[i].entry)),
                head + StringFormat("%s pips, close all", Pips(InpCloseAt)));
      else if(InpHalfAt > 0 && !g_open[i].half && p >= InpHalfAt)
      {
         g_open[i].half = true;
         g_open[i].banked = InpHalfAt / 2;
         if(!g_open[i].traded)
            Notify(StringFormat("%s pips running gold. Close half position now and move SL to entry (%s). (%s from %s)",
                                Pips(InpHalfAt), Px(g_open[i].entry), side, Px(g_open[i].entry)),
                   head + StringFormat("%s pips, close half, move SL to %s", Pips(InpHalfAt), Px(g_open[i].entry)));
      }
      else if(g_open[i].closeAtUtc > 0 && utc >= g_open[i].closeAtUtc)
         Finish(i, g_open[i].half ? g_open[i].banked + p / 2 : p, "time",
                StringFormat("Close all position now at %s pips (%02d:00 UTC). (%s from %s)", Pips(p), InpCloseUTC, side, Px(g_open[i].entry)),
                head + StringFormat("close now at %s pips (%02d:00 UTC)", Pips(p), InpCloseUTC));
   }
}

string Pips(double usd) { return StringFormat("%+.0f", usd * 10); }

void Finish(int i, double resultUsd, string outcome, string message, string shortText)
{
   if(!g_open[i].traded) Notify(message, shortText);
   Log(StringFormat("result,%I64d,%s,,,,,,,,,,%.2f,%.2f,%.2f,%s",
                    g_open[i].id, Stamp(UtcNow()), resultUsd, g_open[i].best, g_open[i].worst, outcome));
   int n = ArraySize(g_open);
   for(int k = i; k < n - 1; k++) g_open[k] = g_open[k + 1];
   ArrayResize(g_open, n - 1);
}

//+------------------------------------------------------------------+
//| Output                                                           |
//+------------------------------------------------------------------+
// The pop-up and Telegram get the full text; the phone gets the short one, through the push queue.
void Notify(string text, string shortText)
{
   if(g_tester) { Print(text); return; }
   if(InpPopup) Alert(text);
   if(InpPush) PushQueue(shortText != "" ? shortText : text);
   SendTelegram(text);
}

// "GoldZoneSignals is running on 87654321 MetaQuotes-Demo (DEMO), Auto trade OFF". Waits (OnTimer retries) until MT5 is logged in
// and connected, so the server and DEMO/REAL are known. Sent once per account: changing the chart's timeframe or
// the inputs re-runs OnInit but keeps g_startupLogin, so only a new start or another account tells the phone.
void StartupPush()
{
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   g_startupDue = login == 0 || !TerminalInfoInteger(TERMINAL_CONNECTED);
   if(g_startupDue || login == g_startupLogin) return;
   g_startupLogin = login;
   bool on = AutoSwitchOn();
   PushQueue("GoldZoneSignals is running on " + AccountLabel() + ", Auto trade " + (on ? "ON" : "OFF") +
             (on && !ChoiceAllows() ? ", but " + ChoiceWhy() : ""));
}

void Log(string line)
{
   if(g_csv == "") return;
   int h = FileOpen(g_csv, FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ);
   if(h == INVALID_HANDLE) { PrintFormat("Couldn't open %s (error %d)", g_csv, GetLastError()); return; }
   bool empty = FileSize(h) == 0;
   FileSeek(h, 0, SEEK_END);
   if(empty)
      FileWriteString(h, "event,id,time_utc,direction,entry,sl,zone_tf,zone_kind,zone_lo,zone_hi,pattern,structure,result_usd,best_usd,worst_usd,outcome\r\n");
   FileWriteString(h, line + "\r\n");
   FileClose(h);
}

string UrlEncode(string s)
{
   uchar b[];
   int n = StringToCharArray(s, b, 0, WHOLE_ARRAY, CP_UTF8) - 1;   // without the closing zero
   string out = "";
   for(int i = 0; i < n; i++)
   {
      uchar c = b[i];
      if((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.' || c == '~')
         out += CharToString(c);
      else
         out += StringFormat("%%%02X", c);
   }
   return out;
}

void SendTelegram(string text)
{
   if(g_tester || InpTgToken == "" || InpTgChat == "") return;
   string body = "chat_id=" + UrlEncode(InpTgChat) + "&text=" + UrlEncode(text);
   char data[], result[];
   string headers;
   int len = StringToCharArray(body, data, 0, WHOLE_ARRAY, CP_UTF8) - 1;
   ArrayResize(data, len);
   ResetLastError();
   int code = WebRequest("POST", "https://api.telegram.org/bot" + InpTgToken + "/sendMessage",
                         "Content-Type: application/x-www-form-urlencoded\r\n", 5000, data, result, headers);
   if(code != 200)
      PrintFormat("Telegram message not sent (HTTP %d, error %d). Add https://api.telegram.org under "
                  "Tools > Options > Expert Advisors > Allow WebRequest, and check the token and chat id.", code, GetLastError());
}

bool CanDraw() { return InpDraw && (!g_tester || MQLInfoInteger(MQL_VISUAL_MODE)); }

void DrawZones()
{
   if(!CanDraw()) return;
   ObjectsDeleteAll(0, "GZS_z_");
   double mid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   datetime right = TimeCurrent() + PeriodSeconds(PERIOD_H4);
   for(int i = 0; i < ArraySize(g_zones); i++)
   {
      Zone z = g_zones[i];
      if(MathAbs((z.hi + z.lo) / 2 - mid) > 60) continue;   // only zones near price
      string name = StringFormat("GZS_z_%d", i);
      ObjectCreate(0, name, OBJ_RECTANGLE, 0, z.born, z.hi, right, z.lo);
      ObjectSetInteger(0, name, OBJPROP_COLOR, z.dir > 0 ? C'38,110,80' : C'130,45,45');
      ObjectSetInteger(0, name, OBJPROP_FILL, true);
      ObjectSetInteger(0, name, OBJPROP_BACK, true);
      ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
      ObjectSetString(0, name, OBJPROP_TOOLTIP, StringFormat("%s %s %s-%s", TfName(z.tf), KindName(z.kind), Px(z.lo), Px(z.hi)));
   }
   ChartRedraw();
}

void DrawSignal(int dir, double price, const Zone &z)
{
   if(!CanDraw()) return;
   string name = StringFormat("GZS_s_%I64d", (long)TimeCurrent());
   ObjectCreate(0, name, dir > 0 ? OBJ_ARROW_BUY : OBJ_ARROW_SELL, 0, TimeCurrent(), price);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, StringFormat("EA %s: %s %s", dir > 0 ? "buy" : "sell", TfName(z.tf), KindName(z.kind)));
   ChartRedraw();
}

//+------------------------------------------------------------------+
