//+------------------------------------------------------------------+
//|                                              GoldGroupCopier.mq5 |
//|  Trades the Telegram group's own gold signals, as the Gold       |
//|  Signals app reads them, with the setup the app sends for the    |
//|  group's EA: a limit at their first price for an hour, or at the |
//|  market within 5 minutes of the post; their SL; half at 1x the   |
//|  risk and the rest at 2x, or all at 1x; closed 24 hours after    |
//|  the post at the latest. Only while the chart's Auto trade is ON.|
//+------------------------------------------------------------------+
#property copyright "mike"
#property version   "1.12"
#property description "Trades the Telegram group's XAUUSD signals as the Gold Signals app reads them, with the setup it"
#property description "sends: a limit at their first price for an hour, or at the market within 5 minutes of the post;"
#property description "their SL; half at 1x the risk and the rest at 2x, or all at 1x; closed 24 hours after the post at"
#property description "the latest. Needs the app running on this PC. Trades only when Auto trade is ON (OFF by default)."

// The setup: the app's EA page replays the group's old signals the four ways above (two entries, two exits), ignoring
// the group's TPs and follow-up messages, and the group's EA uses the way with the most pips. The app writes
// the signals to Common\Files\GoldSignals\group_signals.csv (Feed.mqh), with the group it reads, the group whose EA is
// in use and that EA's setup (Groups.mqh): the copier places only when the groups match, and trades each new signal
// with the setup (Trade.mqh); its waiting limits and open trades keep the setup they were placed with. An app from
// before the EA page sends no setup (format 1): then these inputs are the setup, as in copier 1.00. Nothing here
// decides when to buy or sell.

input group "The group's signals (from the Gold Signals app)"
input int    InpFillMinutes   = 60;       // Delete a limit not filled this many minutes after the post
input double InpHalfAtR       = 1.0;      // No setup from the app: close half and the SL to entry at this many times the risk (0 = off)
input double InpTargetR       = 2.0;      // No setup from the app: TP at this many times the risk
input int    InpCloseHours    = 24;       // Close what's left this many hours after the post (0 = never)

input group "Limits"
input long   InpMagic         = 26120201; // Magic number of the EA's trades
input double InpRiskPct       = 1.0;      // Risk per trade, % of the balance lost at the SL
input double InpMaxLot        = 0.10;     // Largest lot
input double InpMinLotCeilPct = 2.0;      // Minimum lot only if it risks at most this % of the balance
input double InpMaxSpread     = 0.60;     // Largest spread to fill at the market, $
input int    InpMaxTrades     = 3;        // Most trades open or waiting at once (1 on a netting account)
input int    InpMaxTradesDay  = 5;        // Most trades a day (UTC), filled or waiting
input double InpDailyStopPct  = 5.0;      // Daily stop: no new trades once today's closed loss is this % of the balance
input int    InpSlippage      = 30;       // Most slippage, points

input group "Alerts and the Strategy Tester"
input bool   InpPush          = true;     // Push to the MT5 phone app (needs your MetaQuotes ID in Options)
input int    InpTesterGMT     = 2;        // Strategy Tester only: broker's GMT offset in winter
input bool   InpTesterUSDST   = true;     // Strategy Tester only: broker adds an hour in US summer time

bool g_tester = false;

#include <Trade\Trade.mqh>
#define CHOICE_ME "copier"   // this EA in the Gold Signals app's "Which EA trades" switch
#include "GoldGroupCopier\\Choice.mqh"
#include "GoldGroupCopier\\Push.mqh"
#include "GoldGroupCopier\\Groups.mqh"
#include "GoldGroupCopier\\Feed.mqh"
#include "GoldGroupCopier\\Trade.mqh"
#include "GoldGroupCopier\\Panel.mqh"
#include "GoldGroupCopier\\Status.mqh"

bool g_startupDue = false;   // the start-up push waits until MT5 is logged in and connected
long g_startupLogin = 0;     // the account the start-up push was last sent for

//+------------------------------------------------------------------+
int OnInit()
{
   g_tester = (bool)MQLInfoInteger(MQL_TESTER);
   string why;
   if(!AutoInputsOk(why))
   {
      Print("Invalid inputs: ", why, ". The magic number can't be 0: trades placed by hand have magic 0, so the EA would "
            "manage and close them as its own.");
      return INIT_PARAMETERS_INCORRECT;
   }
   if(StringFind(_Symbol, "XAU") < 0 && StringFind(_Symbol, "GOLD") < 0)
      PrintFormat("Warning: made for XAUUSD but attached to %s", _Symbol);

   if(g_tester)
   {
      if(!MQLInfoInteger(MQL_OPTIMIZATION))
         FileDelete(RECORDS_TESTER_FILE, FILE_COMMON);   // each test run starts a fresh record
      if(!FeedRead())   // the test's signals never change: read once
      {
         PrintFormat("No usable Common\\Files\\%s: write it with \"python -m goldsignals copier-feed --all\"", FEED_TESTER_FILE);
         return INIT_FAILED;
      }
      PrintFormat("Gold Group Copier test: %d signals from %s", ArraySize(g_feed), FEED_TESTER_FILE);
   }
   else
      FeedRead();
   PrintFormat("Gold Group Copier ready on %s: limits for %d min, close after %d h, the setup Gold Signals sends (with "
               "none: half at %sx the risk, TP at %sx)", _Symbol, InpFillMinutes, InpCloseHours, AutoNum(InpHalfAtR),
               AutoNum(InpTargetR));

   if(!EventSetTimer(1))   // reads the app's file, places and manages trades, sends queued pushes
      PrintFormat("Couldn't start the 1-second timer (error %d): signals won't be placed", GetLastError());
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
   ObjectsDeleteAll(0, "GGC_");
   Comment("");
}

void OnTimer()
{
   AutoChoiceTimer();   // the app's choice first: it decides whether this EA may trade
   if(g_startupDue) StartupPush();
   if(!g_tester) FeedRead();
   AutoGroupPending();   // live: deletes the waiting limits of any group but the one in use
   AutoCopy();
   AutoManagePending();
   AutoManage();
   PushPump();
   PanelUpdate();
   StatusTimer();   // rewrites the app's status file every 10 seconds
}

void OnTick()
{
   AutoManage();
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
//| Time and text                                                    |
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

// "2026-12-01 13:30"
string Stamp(datetime t)
{
   string s = TimeToString(t, TIME_DATE | TIME_MINUTES);
   StringReplace(s, ".", "-");
   return s;
}

string Px(double v) { return DoubleToString(v, 2); }

// $ as the group's pips: 1 pip = $0.10
string Pips(double usd) { return StringFormat("%+.0f", usd * 10); }

// "GoldGroupCopier is running on 87654321 MetaQuotes-Demo (DEMO), Auto trade OFF". Waits (OnTimer retries) until MT5
// is logged in and connected, so the server and DEMO/REAL are known. Sent once per account.
void StartupPush()
{
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   g_startupDue = login == 0 || !TerminalInfoInteger(TERMINAL_CONNECTED);
   if(g_startupDue || login == g_startupLogin) return;
   g_startupLogin = login;
   bool on = AutoSwitchOn();
   PushQueue("GoldGroupCopier is running on " + AccountLabel() + ", Auto trade " + (on ? "ON" : "OFF") +
             (on && !ChoiceAllows() ? ", but " + ChoiceWhy() : ""));
}
//+------------------------------------------------------------------+
