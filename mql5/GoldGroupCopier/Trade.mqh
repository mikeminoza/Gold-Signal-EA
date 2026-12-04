//+------------------------------------------------------------------+
//|                                      GoldGroupCopier/Trade.mqh   |
//|  Auto trade: when the chart's Auto trade switch is ON, each      |
//|  group signal from the app's file is placed with the setup the   |
//|  app sends: a limit at the first price of its range for an hour, |
//|  or at the market within 5 minutes of the post; their SL; half   |
//|  closed and the SL to entry at 1x the risk and the rest at 2x,   |
//|  or all at 1x; what's left closed 24 hours after the post. Every |
//|  trade it opened is managed to the end, ON or OFF, and across    |
//|  restarts, with the setup it was placed with.                    |
//+------------------------------------------------------------------+
// Adapted from GoldZoneSignals/Trade.mqh: the same switch, limits, locks and restart handling, with GGC_ names. What
// differs: the entry is a limit at the signal's own price (or at the market), and each trade keeps its own levels
// (where half is closed, when the rest is), saved when it's placed. The setup is the file's (format 2, Groups.mqh's
// SetupLevels and MarketTooLate); under format 1 the inputs are the setup (InpHalfAtR, InpTargetR), as in copier 1.00.
//
// Uses from the main file: the inputs, g_tester, UtcNow(), GmtOffset(), Px() and Pips(); g_feed, g_feedHead and
// g_feedGroupKey from Feed.mqh; FeedHeadPlaces(), GroupKeepsLimit(), GroupKeyNum(), GroupKeyText(),
// GroupLegacyApplies(), SetupLevels() and MarketTooLate() from Groups.mqh; ChoiceRead(), ChoiceAllows(), ChoiceKnown()
// and ChoiceWhy() from Choice.mqh; PushQueue(), AccountIsDemo() and AccountLabel() from Push.mqh; and RecordAdd() from
// Status.mqh.
//
// Its state lives in MT5's global variables (F3), shared by every chart in this terminal. <acct> is the login and a
// short hash of the server, so the same login at another broker never shares them. <ticket> is the ticket of the
// order placed for a signal, which is also the id of the position it opens. <key> is the signal's group's key
// (Groups.mqh's GroupKey), because Telegram numbers messages per group: two groups can both have a signal 812.
//   GGC_AUTO_<acct>            1 = Auto trade ON for that account (missing or 0 = OFF)
//   GGC_LIVEOK_<acct>          the live-account confirmation was accepted
//   GGC_V2_<acct>              when this copier first read a file that names the groups (format 2), UTC
//   GGC_S_<acct>_<key>_<id>    the signal's rev the EA acted on: placed, or skipped for good
//   GGC_O_<acct>_<key>_<id>    the ticket of the order placed for it (0 = none, or deleted by the EA)
//   GGC_I_<acct>_<ticket>      the signal of that order
//   GGC_G_<acct>_<ticket>      the signal's group: GroupKeyNum of its key (missing: not known)
//   GGC_X_<acct>_<ticket>      when its limit is deleted if not filled, UTC: the post + InpFillMinutes
//   GGC_L_<acct>_<ticket>      the price where half is closed and the SL moved to entry (0 = never: the setup's
//                              "all1", or InpHalfAtR 0; missing: not saved, so worked out from the inputs)
//   GGC_E_<acct>_<ticket>      when what's left is closed, UTC: the post + InpCloseHours (0 = never)
//   GGC_H_<acct>_<ticket>      the half step: 4 reached, 1 half closed, 2 not split, 3 done
//   GGC_C_<acct>_<ticket>      the time close was pushed
//   GGC_P_<acct>_<key>_<id>    temporary: a chart is placing, replacing or cancelling that signal's order right now
//   GGC_M_<acct>_<ticket>      temporary: a chart is acting on that trade right now
//   GGC_R_<acct>_<ticket>      temporary: the end of that limit (expired, cancelled) was recorded
//   GGC_F_, GGC_A_, GGC_D_     temporary: one push each for "can't close", "Algo Trading is off", and a deal
// The order comment is "GGC <id> <key>". Under format 1 (an app from before the EA page) the signal names and the
// comment have no key, as copier 1.00's did. Under format 2, 1.00's names (GGC_S_<acct>_<id>, ...) and its comment
// "GGC <id>" count only for a signal posted before GGC_V2_ (Groups.mqh's GroupLegacyApplies): what 1.00 placed in the
// last hour isn't placed again, and a 1.00 name from weeks ago doesn't block another group's signal with that id.

#define AUTO_OFF        "Auto trade is off"
#define AUTO_LOCK_SECS  600   // a lock older than this was left by a chart that stopped mid-step
#define AUTO_BACKOFF    60    // seconds to wait after the server refuses for a reason that takes time to clear
#define AUTO_RETRY      10    // seconds to wait after the server refuses an order for another reason
#define AUTO_HALF_TRIES 5     // failed half closes before the step moves the SL without it

// AutoPlace's answers
#define PLACE_DONE   0        // placed, here or by another chart
#define PLACE_WAIT   1        // not now: tried again next second, until the signal's hour is over
#define PLACE_SKIP   2        // never: the signal can't be traded

// What a signal needs (AutoTodo)
#define TODO_NONE    0
#define TODO_PLACE   1
#define TODO_REPLACE 2        // its limit is waiting, but the signal changed
#define TODO_CANCEL  3        // its limit is waiting, but the signal was deleted or marked not taken
#define TODO_KEEP    4        // the signal changed after its order filled (or was deleted by hand): leave it

// The half step's states, in GGC_H_<acct>_<ticket>
#define HALF_NONE    0
#define HALF_CLOSED  1
#define HALF_NOSPLIT 2
#define HALF_DONE    3
#define HALF_REACHED 4

// CTrade's PositionClosePartial works on hedging accounts only. On a netting account ClosePart sends the opposite
// deal tied to the position's ticket, so it can only shrink that position, never open a reverse one.
class CGgcTrade : public CTrade
{
public:
   void Reset() { ClearStructures(); }   // so a refused call never shows the previous call's retcode

   bool ClosePart(const ulong ticket, const double volume)
   {
      if(IsHedging()) return PositionClosePartial(ticket, volume);
      if(IsStopped(__FUNCTION__) || !PositionSelectByTicket(ticket)) return false;
      string symbol = PositionGetString(POSITION_SYMBOL);
      bool   buy    = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
      double have   = PositionGetDouble(POSITION_VOLUME);
      ClearStructures();
      if(!FillingCheck(symbol)) return false;
      m_request.action    = TRADE_ACTION_DEAL;
      m_request.position  = ticket;
      m_request.symbol    = symbol;
      m_request.volume    = MathMin(volume, have);
      m_request.type      = buy ? ORDER_TYPE_SELL : ORDER_TYPE_BUY;
      m_request.price     = SymbolInfoDouble(symbol, buy ? SYMBOL_BID : SYMBOL_ASK);
      m_request.magic     = m_magic;
      m_request.deviation = m_deviation;
      return OrderSend(m_request, m_result);
   }
};

// A signal's levels, with the setup (AutoPlanLevels)
struct CopyPlan
{
   double first;   // the entry: the limit, at the first price of the range (the top of a buy range, the bottom of a
                   // sell range); or, for the setup's market entry, the price at the market (AutoPlace)
   double sl;      // their SL
   double risk;    // first to SL, $
   double half;    // where half is closed: first + 1x the risk ("half"), or InpHalfAtR x under format 1 (0 = no half step)
   double tp;      // the TP: first + 2x the risk ("half"), 1x ("all1"), or InpTargetR x under format 1
   double tp1;     // the group's own first and last TP (0: none), which the "group" exits use: `half` is then their
   double tpLast;  // first TP and `tp` their last
   bool   own;     // `half` and `tp` are the group's own TPs
};

// What this chart remembers about each EA trade during this session
struct AutoTradeState
{
   ulong    ticket;
   bool     checked;        // AutoRecover has looked at it
   datetime loadingSince;   // TimeLocal(): AutoRecover has been waiting for the minute bars to load
   int      halfFails;      // half closes refused for reasons that might clear
   datetime retryAt;        // TimeLocal(): wait until then after the server refused (market closed, ...)
   datetime blockedSince;   // TimeLocal(): a step has been due while Algo Trading was off
   datetime scheduleTryAt;  // TimeLocal(): the next request allowed while the schedule says the market is closed
   datetime closeFailSince; // TimeLocal(): the time close has been failing since then
};

// Why a signal wasn't placed yet, so each reason is recorded once, and when to try again after a refusal
struct AutoWaitState
{
   long     id;
   string   group;          // the signal's group's key ("" under format 1)
   string   why;
   datetime retryAt;        // TimeLocal()
};

CGgcTrade      g_trade;
AutoTradeState g_autoTrades[];
AutoWaitState  g_waits[];
ulong          g_gone[];          // limits this chart deleted: a lagging order list never makes them look placed
string         g_autoLast = "";   // the last thing Auto trade did, for the panel
datetime       g_autoLastUtc = 0;
string         g_warnKey[];       // AutoWarn: what was printed and when, so retries print once a minute
datetime       g_warnAt[];
string         g_hashServer = "";
string         g_hash = "";
long           g_magicPos[];      // AutoEntryMagic's cache: position ids
long           g_magicVal[];      //                         and their entry deal's magic

//+------------------------------------------------------------------+
//| Names and small helpers                                          |
//+------------------------------------------------------------------+
// A short hash of the server's name (FNV-1a), e.g. "1A2B3C4D"
string AutoServerHash()
{
   string server = AccountInfoString(ACCOUNT_SERVER);
   if(g_hash != "" && server == g_hashServer) return g_hash;
   uchar b[];
   int n = StringToCharArray(server, b, 0, WHOLE_ARRAY, CP_UTF8) - 1;
   uint h = (uint)2166136261;
   for(int i = 0; i < n; i++)
   {
      h ^= b[i];
      h *= 16777619;
   }
   g_hashServer = server;
   g_hash = StringFormat("%08X", h);
   return g_hash;
}

bool   AutoLoggedIn()   { return AccountInfoInteger(ACCOUNT_LOGIN) != 0 && (g_tester || AccountInfoString(ACCOUNT_SERVER) != ""); }
string AutoAccountKey() { return StringFormat("%I64d_%s", AccountInfoInteger(ACCOUNT_LOGIN), AutoServerHash()); }
// At most 4 + 6 + 1 + 29 = 40 characters
string AutoName(string what) { return "GGC_" + what + "_" + AutoAccountKey(); }
// At most 4 + 1 + 1 + 29 + 1 + 20 = 56 characters, under MT5's 63
string AutoTicketName(string what, ulong ticket) { return StringFormat("GGC_%s_%s_%I64u", what, AutoAccountKey(), ticket); }
// A signal's name in its group, GGC_S_<acct>_<key>_<id>: at most 4 + 1 + 1 + 29 + 1 + 8 + 1 + 10 = 55 characters, as a
// Telegram message id has at most 10 digits. Without a key it's copier 1.00's GGC_S_<acct>_<id>.
string AutoGroupSignalName(string what, string key, long id)
{
   if(key == "") return StringFormat("GGC_%s_%s_%I64d", what, AutoAccountKey(), id);
   return StringFormat("GGC_%s_%s_%s_%I64d", what, AutoAccountKey(), key, id);
}
// The name for a signal of the file's group: without a key under format 1, as today
string AutoSignalName(string what, long id) { return AutoGroupSignalName(what, g_feedGroupKey, id); }
// An order's comment, "GGC 812 772C642C": the signal and its group's key, at most 4 + 10 + 1 + 8 = 23 of MT5's 31
// characters. "GGC 812" under format 1, as copier 1.00's.
string AutoTag(long id)
{
   if(g_feedGroupKey == "") return StringFormat("GGC %I64d", id);
   return StringFormat("GGC %I64d %s", id, g_feedGroupKey);
}

// The signal id in an order's comment, "GGC 812 772C642C" or 1.00's "GGC 812" (0 if it isn't one). The broker may add
// to the end.
long AutoTagId(string comment)
{
   if(StringFind(comment, "GGC ") != 0) return 0;
   int n = StringLen(comment), k = 4;
   while(k < n && StringGetCharacter(comment, k) >= '0' && StringGetCharacter(comment, k) <= '9') k++;
   return k > 4 ? StringToInteger(StringSubstr(comment, 4, k - 4)) : 0;
}

bool AutoHexDigit(ushort c) { return (c >= '0' && c <= '9') || (c >= 'A' && c <= 'F'); }

// The group key in an order's comment: "772C642C" for "GGC 812 772C642C", "" for copier 1.00's "GGC 812" (or anything
// else). The broker may add to the end.
string AutoTagGroup(string comment)
{
   if(AutoTagId(comment) <= 0) return "";
   int n = StringLen(comment), k = 4;
   while(k < n && StringGetCharacter(comment, k) >= '0' && StringGetCharacter(comment, k) <= '9') k++;
   if(k + 9 > n || StringGetCharacter(comment, k) != ' ') return "";   // a space, then 8 hex digits
   for(int i = k + 1; i < k + 9; i++)
      if(!AutoHexDigit(StringGetCharacter(comment, i))) return "";
   if(k + 9 < n && AutoHexDigit(StringGetCharacter(comment, k + 9))) return "";   // more than 8: not a key
   return StringSubstr(comment, k + 1, 8);
}

double AutoGetNum(string name, double otherwise) { return GlobalVariableCheck(name) ? GlobalVariableGet(name) : otherwise; }

// The group of the signal an order or trade was placed for (GGC_G_), "" when it isn't known: copier 1.00's or
// placed under format 1, until the first format-2 file gives them its group (AutoGroupAdopt).
string AutoTicketGroup(ulong ticket) { return ticket > 0 ? GroupKeyText(AutoGetNum(AutoTicketName("G", ticket), 0)) : ""; }

// An order's or trade's group: GGC_G_, else its comment's (MT5 stopped before the EA saved its ticket).
string AutoOrderGroup(ulong ticket, string comment)
{
   string key = AutoTicketGroup(ticket);
   return key != "" ? key : AutoTagGroup(comment);
}

// When this copier first read a file that names the groups (format 2), UTC; 0 not yet
datetime AutoV2() { return (datetime)(long)AutoGetNum(AutoName("V2"), 0); }

// The signal an order or position was placed for: saved when it was placed, or its comment. 0 if not known.
long AutoTicketSignal(ulong ticket, string comment)
{
   string key = AutoTicketName("I", ticket);
   if(GlobalVariableCheck(key)) return (long)MathRound(GlobalVariableGet(key));
   return AutoTagId(comment);
}

bool AutoHedging() { return AccountInfoInteger(ACCOUNT_MARGIN_MODE) == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING; }

// MT5's Algo Trading button and the EA's own "Allow Algo Trading" tick
bool AutoAlgoAllowed() { return TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && MQLInfoInteger(MQL_TRADE_ALLOWED); }

bool AutoDone(uint rc) { return rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_DONE_PARTIAL || rc == TRADE_RETCODE_PLACED; }

bool AutoPendingType(ENUM_ORDER_TYPE type) { return type != ORDER_TYPE_BUY && type != ORDER_TYPE_SELL && type != ORDER_TYPE_CLOSE_BY; }

// Refusals that retrying every second won't clear: wait AUTO_BACKOFF seconds instead
bool AutoBackoffCode(uint rc)
{
   return rc == TRADE_RETCODE_TRADE_DISABLED || rc == TRADE_RETCODE_MARKET_CLOSED || rc == TRADE_RETCODE_TOO_MANY_REQUESTS ||
          rc == TRADE_RETCODE_SERVER_DISABLES_AT || rc == TRADE_RETCODE_CONNECTION;
}

string AutoReason()
{
   uint rc = g_trade.ResultRetcode();
   return rc == 0 ? "no reply" : g_trade.ResultRetcodeDescription();
}

string AutoFail() { return StringFormat("%s (%u)", AutoReason(), g_trade.ResultRetcode()); }

void AutoTradeSetup()
{
   g_trade.SetExpertMagicNumber((ulong)InpMagic);
   g_trade.SetDeviationInPoints((ulong)MathMax(InpSlippage, 0));
   g_trade.SetTypeFillingBySymbol(_Symbol);
   g_trade.SetMarginMode();
   g_trade.LogLevel(LOG_LEVEL_NO);   // this file prints what happened; retries would flood the log
   g_trade.Reset();
}

int AutoVolDigits()
{
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   int d = 0;
   while(d < 8 && MathAbs(step * MathPow(10, d) - MathRound(step * MathPow(10, d))) > 1e-7) d++;
   return d;
}

string AutoLots(double lots) { return DoubleToString(lots, MathMax(AutoVolDigits(), 2)); }

double AutoNormPrice(double p)
{
   double tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tick <= 0) tick = _Point;
   return NormalizeDouble(MathRound(p / tick) * tick, _Digits);
}

// "2", "1.5": a setting without trailing zeros
string AutoNum(double v)
{
   string s = DoubleToString(v, 2);
   while(StringFind(s, ".") >= 0 && (StringSubstr(s, StringLen(s) - 1) == "0" || StringSubstr(s, StringLen(s) - 1) == "."))
   {
      bool dot = StringSubstr(s, StringLen(s) - 1) == ".";
      s = StringSubstr(s, 0, StringLen(s) - 1);
      if(dot) break;
   }
   return s;
}

// "$12.00" on a USD account, "12.00 EUR" on others
string AutoMoney(double v)
{
   string cur = AccountInfoString(ACCOUNT_CURRENCY);
   return cur == "USD" ? StringFormat("$%.2f", v) : StringFormat("%.2f %s", v, cur);
}

// "10:41 UTC"
string AutoHm(datetime utc) { return TimeToString(utc, TIME_MINUTES) + " UTC"; }

// Prints at most once a minute per key, so a step retried every second doesn't flood the Experts log.
void AutoWarn(string key, string text)
{
   datetime now = TimeLocal();
   int n = ArraySize(g_warnKey);
   for(int i = 0; i < n; i++)
   {
      if(g_warnKey[i] != key) continue;
      if(now - g_warnAt[i] < 60) return;
      g_warnAt[i] = now;
      Print(text);
      return;
   }
   ArrayResize(g_warnKey, n + 1);
   ArrayResize(g_warnAt, n + 1);
   g_warnKey[n] = key;
   g_warnAt[n] = now;
   Print(text);
}

void AutoPush(string text)
{
   Print("Auto trade: ", text);
   PushQueue(text);
}

// What the panel shows as the last thing Auto trade did
void AutoSetLast(string text)
{
   g_autoLast = text;
   g_autoLastUtc = UtcNow();
}

// A flag that must survive a restart, written to disk at once.
void AutoSetFlag(string name, double value)
{
   GlobalVariableSet(name, value);
   GlobalVariablesFlush();
}

// Atomically claims a temporary global variable (gone when MT5 closes): true for the first caller only, whichever
// chart or copy of the EA that is.
bool AutoClaim(string name)
{
   if(!GlobalVariableCheck(name)) GlobalVariableTemp(name);
   return GlobalVariableSetOnCondition(name, 1, 0);
}

// The lock a chart holds while it acts on one signal or trade, so two charts never act on it twice. It holds a stamp
// unique to this taking (the time, plus this EA's microsecond count); one older than AUTO_LOCK_SECS was left by a
// chart that stopped mid-step, and is taken over.
bool AutoLockTrade(string name, double &stamp)
{
   stamp = (double)TimeLocal() + (double)(GetMicrosecondCount() % 1000000) / 1000000.0;
   if(!GlobalVariableCheck(name)) GlobalVariableTemp(name);
   if(GlobalVariableSetOnCondition(name, stamp, 0)) return true;
   double held = GlobalVariableGet(name);
   return held > 0 && stamp - held > AUTO_LOCK_SECS && GlobalVariableSetOnCondition(name, stamp, held);
}

// Releases the lock only if it's still ours (it may have been taken over).
void AutoUnlockTrade(string name, double stamp) { GlobalVariableSetOnCondition(name, 0, stamp); }

int AutoState(ulong ticket)
{
   int n = ArraySize(g_autoTrades);
   for(int i = 0; i < n; i++)
      if(g_autoTrades[i].ticket == ticket) return i;
   ArrayResize(g_autoTrades, n + 1);
   g_autoTrades[n].ticket = ticket;
   g_autoTrades[n].checked = false;
   g_autoTrades[n].loadingSince = 0;
   g_autoTrades[n].halfFails = 0;
   g_autoTrades[n].retryAt = 0;
   g_autoTrades[n].blockedSince = 0;
   g_autoTrades[n].scheduleTryAt = 0;
   g_autoTrades[n].closeFailSince = 0;
   return n;
}

void AutoBackoff(int k)
{
   if(AutoBackoffCode(g_trade.ResultRetcode())) g_autoTrades[k].retryAt = TimeLocal() + AUTO_BACKOFF;
}

// Whether the symbol's trade session is open now, by its schedule. True when the broker gives no schedule (can't
// tell). Holidays aren't in the schedule: those show as a refused order (market closed), which backs off. The
// schedule can be wrong, so AutoManageOne still sends one request every 5 minutes while this says closed.
bool AutoSessionOpen()
{
   MqlDateTime d;
   TimeToStruct(TimeTradeServer(), d);
   long now = d.hour * 3600 + d.min * 60 + d.sec;
   datetime from, to;
   for(uint i = 0; i < 16; i++)
   {
      if(!SymbolInfoSessionTrade(_Symbol, (ENUM_DAY_OF_WEEK)d.day_of_week, i, from, to)) break;
      long f = (long)from, t = (long)to;
      if(t <= f) t += 86400;
      if(now >= f && now < t) return true;
   }
   int yesterday = (d.day_of_week + 6) % 7;   // a session listed only on the day before, running past midnight
   for(uint i = 0; i < 16; i++)
   {
      if(!SymbolInfoSessionTrade(_Symbol, (ENUM_DAY_OF_WEEK)yesterday, i, from, to)) break;
      long f = (long)from, t = (long)to;
      if(t <= f) t += 86400;
      if(t > 86400 && now + 86400 >= f && now + 86400 < t) return true;
   }
   for(int day = 0; day < 7; day++)   // closed now, unless no day has a schedule at all
      if(SymbolInfoSessionTrade(_Symbol, (ENUM_DAY_OF_WEEK)day, 0, from, to)) return false;
   return true;
}

// The magic number of a position's entry deal (it never changes, so it's cached). Tries 3 times, as history can lag;
// false when its deals still can't be read. Changes the history selection.
bool AutoEntryMagic(long positionId, long &magic)
{
   int n = ArraySize(g_magicPos);
   for(int i = 0; i < n; i++)
      if(g_magicPos[i] == positionId) { magic = g_magicVal[i]; return true; }
   for(int attempt = 0; attempt < 3; attempt++)
   {
      if(attempt > 0) Sleep(100);
      if(!HistorySelectByPosition(positionId)) continue;
      int m = HistoryDealsTotal();
      for(int i = 0; i < m; i++)
      {
         ulong d = HistoryDealGetTicket(i);
         if(d == 0 || HistoryDealGetInteger(d, DEAL_ENTRY) != DEAL_ENTRY_IN) continue;
         magic = HistoryDealGetInteger(d, DEAL_MAGIC);
         ArrayResize(g_magicPos, n + 1);
         ArrayResize(g_magicVal, n + 1);
         g_magicPos[n] = positionId;
         g_magicVal[n] = magic;
         return true;
      }
   }
   return false;
}

//+------------------------------------------------------------------+
//| The switch                                                       |
//+------------------------------------------------------------------+
// The chart's button: ON when GGC_AUTO_<acct> is 1 and, on a live account, its confirmation was accepted. Always ON
// in the Strategy Tester, which has no button to click and no real money.
bool AutoSwitchOn()
{
   if(g_tester) return true;
   if(!AutoLoggedIn()) return false;
   string key = AutoName("AUTO");
   if(!GlobalVariableCheck(key) || GlobalVariableGet(key) < 0.5) return false;
   return AccountIsDemo() || GlobalVariableCheck(AutoName("LIVEOK"));
}

// Auto trade: the button is ON and the Gold Signals app lets this EA trade (Choice.mqh). The tester ignores the app.
bool AutoIsOn() { return AutoSwitchOn() && (g_tester || ChoiceAllows()); }

// First in OnTimer, live only: reads the app's choice. While the button is ON but the app has chosen another EA (or
// none), this EA's waiting limits are deleted; its open trades are still managed to the end.
void AutoChoiceTimer()
{
   if(g_tester) return;
   bool before = ChoiceAllows();
   ChoiceRead();
   AutoAppRequest();
   if(ChoiceAllows() || !ChoiceKnown() || !AutoSwitchOn()) return;   // not read yet: hold, delete nothing
   if(before)
      PrintFormat("Auto trade: switched off in Gold Signals (%s): no new trades; trades already open are still managed",
                  ChoiceWhy());
   AutoDeleteAllPending("switched off in Gold Signals: " + ChoiceWhy());   // a refused delete is tried again next second
}

// The Gold Signals app's own Auto trade switch (the auto lines of ea_choice.txt, Choice.mqh). A request is done once:
// its id, the second it was asked, is kept in GGC_APPID. One older than AUTO_APP_FRESH seconds is left alone, so a request
// still in the file when the EA starts another day does nothing. It must name this EA and the account MT5 is logged
// into. The answer goes to the status file at once: "<id> ok", or "<id> <why not>".
#define AUTO_APP_FRESH 120

string g_autoAppResult = "";

void AutoAppRequest()
{
   if(g_choiceAutoId <= 0 || g_choiceAutoEa != CHOICE_ME) return;
   if(g_choiceAuto != "on" && g_choiceAuto != "off") return;
   if(!AutoLoggedIn()) return;   // tried again next second, while the request is new
   string key = "GGC_APPID";
   if(GlobalVariableCheck(key) && (long)MathRound(GlobalVariableGet(key)) >= g_choiceAutoId) return;   // done already
   long age = (long)UtcNow() - g_choiceAutoId;
   if(age > AUTO_APP_FRESH || age < -AUTO_APP_FRESH) return;

   bool on = g_choiceAuto == "on";
   string why = "";
   bool ok = false;
   if(StringFormat("%I64d", AccountInfoInteger(ACCOUNT_LOGIN)) != g_choiceAutoAccount)
      why = "MT5 is logged into another account than the one Gold Signals showed";
   else
      ok = AutoSetOn(on, why, true);
   AutoSetFlag(key, (double)g_choiceAutoId);
   g_autoAppResult = StringFormat("%I64d %s", g_choiceAutoId, ok ? "ok" : why);
   if(!ok) PrintFormat("Auto trade not turned %s from Gold Signals: %s", on ? "on" : "off", why);
   StatusWrite();
}

bool AutoInputsOk(string &why)
{
   if(InpMagic <= 0)                why = "the magic number must be above 0";
   else if(InpFillMinutes < 1)      why = "the minutes to fill a limit must be at least 1";
   else if(InpTargetR <= 0)         why = "the TP must be above 0 times the risk";
   else if(InpHalfAtR < 0 || (InpHalfAtR > 0 && InpHalfAtR >= InpTargetR))
                                    why = "the half close must be 0 (off) or below the TP, in times the risk";
   else if(InpCloseHours < 0)       why = "the hours before closing can't be below 0";
   else if(InpRiskPct <= 0)         why = "the risk per trade must be above 0%";
   else if(InpMaxLot <= 0)          why = "the max lot must be above 0";
   else if(InpMinLotCeilPct < 0)    why = "the minimum-lot ceiling can't be below 0%";
   else if(InpMaxSpread <= 0)       why = "the max spread must be above $0";
   else if(InpMaxTrades < 1)        why = "the trades open must be at least 1";
   else if(InpMaxTradesDay < 1)     why = "the trades a day must be at least 1";
   else if(InpDailyStopPct <= 0)    why = "the daily stop must be above 0%";
   else if(InpSlippage < 0)         why = "the slippage can't be below 0";
   else return true;
   why = "check the inputs: " + why;
   return false;
}

// Turns Auto trade ON or OFF for the account MT5 is logged into. ON asks once on a live account; OFF deletes the
// EA's waiting limits and leaves its open trades to be managed to the end.
// fromApp: asked with the Gold Signals app's switch, where a live account was confirmed, so nothing is asked here.
bool AutoSetOn(bool on, string &why, bool fromApp = false)
{
   why = "";
   if(g_tester) { why = "in the Strategy Tester Auto trade is always on"; return false; }
   if(!AutoLoggedIn()) { why = "MT5 isn't logged into an account yet"; return false; }
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   string account = AutoAccountKey();

   if(!on)
   {
      AutoSetFlag(AutoName("AUTO"), 0);
      AutoDeleteAllPending("Auto trade was turned off");
      PrintFormat("Auto trade OFF on %s%s: no new trades; trades already open are still managed", AccountLabel(),
                  fromApp ? " (from Gold Signals)" : "");
      return true;
   }

   if(!AutoInputsOk(why)) return false;
   if(!AccountIsDemo() && !GlobalVariableCheck(AutoName("LIVEOK")))
   {
      string ask = StringFormat("Turn on Auto trade for the LIVE account %I64d (%s)? The EA will place the group's signals "
                                "as real trades with real money.", login, AccountInfoString(ACCOUNT_SERVER));
      if(!fromApp && MessageBox(ask, "GoldGroupCopier", MB_YESNO | MB_ICONWARNING) != IDYES) { why = "not confirmed"; return false; }
      if(AutoAccountKey() != account) { why = "the account changed while asking: try again"; return false; }
      AutoSetFlag(AutoName("LIVEOK"), 1);
   }
   AutoSetFlag(AutoName("AUTO"), 1);
   PrintFormat("Auto trade ON on %s%s", AccountLabel(), fromApp ? " (from Gold Signals)" : "");
   return true;
}

//+------------------------------------------------------------------+
//| Waiting limits                                                   |
//+------------------------------------------------------------------+
// "BUY limit @4185.00", for the selected order
string AutoOrderLabel()
{
   ENUM_ORDER_TYPE type = (ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
   bool buy = type == ORDER_TYPE_BUY_LIMIT || type == ORDER_TYPE_BUY_STOP || type == ORDER_TYPE_BUY_STOP_LIMIT;
   return StringFormat("%s limit @%s", buy ? "BUY" : "SELL", Px(OrderGetDouble(ORDER_PRICE_OPEN)));
}

// "Signal 812" or, when the signal isn't known, "Order #123456"
string AutoSignalLabel(long id, ulong ticket) { return id > 0 ? StringFormat("Signal %I64d", id) : StringFormat("Order #%I64u", ticket); }

// When the selected limit is deleted if not filled, UTC: saved when it was placed, else its expiry, else an hour after
// it was placed.
datetime AutoOrderUntil(ulong ticket)
{
   string key = AutoTicketName("X", ticket);
   if(GlobalVariableCheck(key)) return (datetime)(long)GlobalVariableGet(key);
   datetime exp = (datetime)OrderGetInteger(ORDER_TIME_EXPIRATION);
   if(exp > 0) return exp - GmtOffset();
   return (datetime)OrderGetInteger(ORDER_TIME_SETUP) - GmtOffset() + InpFillMinutes * 60;
}

// Deletes one of the EA's waiting limits and records it as `state` (expired, cancelled) because of `detail`. True
// when it's gone, here or already; false when the server refused (tried again next second).
bool AutoDeleteOrder(ulong ticket, string state, string detail)
{
   if(!OrderSelect(ticket)) return true;   // gone already: filled, or deleted elsewhere (recorded there)
   long id = AutoTicketSignal(ticket, OrderGetString(ORDER_COMMENT));
   string label = AutoOrderLabel();
   double lots = OrderGetDouble(ORDER_VOLUME_CURRENT), price = OrderGetDouble(ORDER_PRICE_OPEN);
   string ended = AutoTicketName("R", ticket);
   if(!AutoClaim(ended)) return true;   // another chart is deleting it, or its end was recorded
   AutoTradeSetup();
   if(!(g_trade.OrderDelete(ticket) && AutoDone(g_trade.ResultRetcode())))
   {
      GlobalVariableSet(ended, 0);   // not deleted: the next try, or its own end, records it
      if(!OrderSelect(ticket)) return true;   // filled or deleted meanwhile
      AutoWarn("delete " + (string)ticket, StringFormat("Auto trade: couldn't delete limit #%I64u: %s. Trying again.", ticket, AutoFail()));
      return false;
   }
   int n = ArraySize(g_gone);
   ArrayResize(g_gone, n + 1);
   g_gone[n] = ticket;
   RecordAdd(id, state, ticket, lots, price, detail);
   AutoPush(StringFormat("%s: %s deleted: %s", AutoSignalLabel(id, ticket), label, detail));
   AutoSetLast(StringFormat("%s: limit deleted: %s", AutoSignalLabel(id, ticket), detail));
   return true;
}

// After the EA deleted a limit: its signal's order name (GGC_O_) is set to 0, deleted by the EA, so a signal that
// changes later is placed again rather than taken as filled. That's the name that holds this ticket: its group's, or
// copier 1.00's, never another group's signal with the same id.
void AutoForgetOrder(ulong ticket)
{
   long id = AutoTicketSignal(ticket, "");
   if(id <= 0) return;
   string key = AutoTicketGroup(ticket);
   string names[2];
   names[0] = AutoGroupSignalName("O", key, id);
   names[1] = AutoGroupSignalName("O", "", id);   // the same name when the key isn't known
   for(int i = 0; i < 2; i++)
      if(GlobalVariableCheck(names[i]) && (ulong)MathRound(GlobalVariableGet(names[i])) == ticket)
         AutoSetFlag(names[i], 0);
}

// Deletes all the EA's waiting limits on this symbol (Auto trade turned off).
void AutoDeleteAllPending(string detail)
{
   if(InpMagic <= 0) return;   // never touch orders placed by hand
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket == 0 || OrderGetInteger(ORDER_MAGIC) != InpMagic || OrderGetString(ORDER_SYMBOL) != _Symbol) continue;
      if(!AutoPendingType((ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE))) continue;
      if(AutoDeleteOrder(ticket, "cancelled", detail)) AutoForgetOrder(ticket);
   }
}

// Every second, ON or OFF: a limit still waiting when its signal's hour is over is deleted. The broker deletes it at
// the same time when it takes expiry times; this is for those that don't, and for MT5 having been closed.
void AutoManagePending()
{
   if(InpMagic <= 0 || !AutoLoggedIn()) return;
   datetime now = UtcNow();
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket == 0 || OrderGetInteger(ORDER_MAGIC) != InpMagic || OrderGetString(ORDER_SYMBOL) != _Symbol) continue;
      if(!AutoPendingType((ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE))) continue;
      if(now < AutoOrderUntil(ticket)) continue;
      if(!AutoAlgoAllowed())
      {
         AutoWarn("expire " + (string)ticket, StringFormat("Auto trade: can't delete limit #%I64u, whose hour is over: Algo Trading is off", ticket));
         continue;
      }
      AutoDeleteOrder(ticket, "expired", StringFormat("not filled within %d min of the signal", InpFillMinutes));
   }
}

// Whether an order or trade is the EA's: its magic, or a GGC comment (a chart with another magic number)
bool AutoIsGgc(long magic, string comment) { return magic == InpMagic || AutoTagId(comment) > 0; }

// The first time a file names the groups (GGC_V2_<acct> not set yet): that time is saved, and every EA order and trade
// without a group (copier 1.00's, or placed under format 1) is given the file's group, the group the app was reading
// when they were placed. From then on 1.00's names count only for signals posted before that time. Only while MT5 is
// connected: before that its list of the account's orders and trades may not have loaded yet.
void AutoGroupAdopt()
{
   string v2 = AutoName("V2");
   if(g_feedGroupKey == "" || !TerminalInfoInteger(TERMINAL_CONNECTED) || GlobalVariableCheck(v2)) return;
   double key = GroupKeyNum(g_feedGroupKey);
   int adopted = 0;
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket == 0 || !AutoIsGgc(OrderGetInteger(ORDER_MAGIC), OrderGetString(ORDER_COMMENT))) continue;
      if(AutoTicketGroup(ticket) != "") continue;
      GlobalVariableSet(AutoTicketName("G", ticket), key);
      adopted++;
   }
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) == 0 || !AutoIsGgc(PositionGetInteger(POSITION_MAGIC), PositionGetString(POSITION_COMMENT))) continue;
      ulong pid = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
      if(AutoTicketGroup(pid) != "") continue;
      GlobalVariableSet(AutoTicketName("G", pid), key);
      adopted++;
   }
   GlobalVariableSet(v2, (double)UtcNow());
   GlobalVariablesFlush();
   PrintFormat("Auto trade: Gold Signals now names the groups. Orders and trades from before: %d, given the group it reads (%s)",
               adopted, g_feedGroupKey);
}

// The backstop for AutoGroupAdopt, for the selected limit when it has no group: copier 1.00's ("GGC <id>", no key),
// placed before the first format-2 read, that MT5 hadn't listed yet when the adoption ran. It's given the file's
// group now, as the adoption would have. Returns its group: the file's if adopted, else "" (not known).
string AutoAdoptLate(ulong ticket, string comment)
{
   datetime v2 = AutoV2();
   if(v2 == 0 || g_feedGroupKey == "" || AutoTagId(comment) <= 0 || AutoTagGroup(comment) != "") return "";
   datetime placedUtc = (datetime)OrderGetInteger(ORDER_TIME_SETUP) - GmtOffset();
   if(placedUtc >= v2) return "";
   AutoSetFlag(AutoTicketName("G", ticket), GroupKeyNum(g_feedGroupKey));
   PrintFormat("Auto trade: limit #%I64u from before Gold Signals named the groups given the group it reads (%s)", ticket,
               g_feedGroupKey);
   return g_feedGroupKey;
}

// Every second, live, once a file that names the groups (format 2) has been read: the EA's waiting limits on this
// symbol that aren't the group in use's are deleted. All of them while the file doesn't place (no group's EA in use,
// the app reading another group, a setup this copier doesn't know); else those of another group (the app switched).
// Open trades are left alone: they finish with their own levels. Nothing until MT5 is connected: before that its
// list of the account's orders may not have loaded, and deleting fails anyway.
void AutoGroupPending()
{
   if(g_tester || g_feedHead.format != 2 || InpMagic <= 0 || !AutoLoggedIn()) return;
   if(!TerminalInfoInteger(TERMINAL_CONNECTED)) return;
   AutoGroupAdopt();
   string why;
   if(FeedHeadPlaces(g_feedHead, why)) why = "Gold Signals switched to another group";
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket == 0 || OrderGetInteger(ORDER_MAGIC) != InpMagic || OrderGetString(ORDER_SYMBOL) != _Symbol) continue;
      if(!AutoPendingType((ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE))) continue;
      string comment = OrderGetString(ORDER_COMMENT);
      string key = AutoOrderGroup(ticket, comment);
      if(key == "") key = AutoAdoptLate(ticket, comment);   // 1.00's limit, listed after the adoption ran
      if(GroupKeepsLimit(g_feedHead, GroupKeyNum(key))) continue;
      if(AutoDeleteOrder(ticket, "cancelled", why)) AutoForgetOrder(ticket);   // a refused delete is tried again next second
   }
}

// The EA's waiting limits, on any symbol
int AutoPendingCount()
{
   int n = 0;
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket > 0 && OrderGetInteger(ORDER_MAGIC) == InpMagic && AutoPendingType((ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE))) n++;
   }
   return n;
}

// The EA's open trades, on any symbol
int AutoOpenCount()
{
   int n = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
      if(PositionGetTicket(i) > 0 && PositionGetInteger(POSITION_MAGIC) == InpMagic) n++;
   return n;
}

//+------------------------------------------------------------------+
//| Today (UTC)                                                      |
//+------------------------------------------------------------------+
// Today's UTC midnight in server time, the clock deal times use.
datetime AutoDayStart()
{
   long utc = (long)UtcNow();
   return (datetime)(utc - utc % 86400 + GmtOffset());
}

// The EA's entries today, and its realised P/L today: profit, swap, commission and fees of every deal today that
// belongs to a trade the EA opened, closed by the EA, the broker or by hand. False when the history can't be read.
bool AutoToday(int &trades, double &pnl)
{
   trades = 0;
   pnl = 0;
   if(!HistorySelect(AutoDayStart(), TimeCurrent() + 86400)) return false;
   long   otherPos[];   // exits without the EA's magic: their trade's entry decides
   double otherPnl[];
   int n = HistoryDealsTotal();
   for(int i = 0; i < n; i++)
   {
      ulong d = HistoryDealGetTicket(i);
      if(d == 0) continue;
      long type = HistoryDealGetInteger(d, DEAL_TYPE);
      if(type != DEAL_TYPE_BUY && type != DEAL_TYPE_SELL) continue;   // balance, credit, ...
      long entry = HistoryDealGetInteger(d, DEAL_ENTRY);
      double v = HistoryDealGetDouble(d, DEAL_PROFIT) + HistoryDealGetDouble(d, DEAL_SWAP) +
                 HistoryDealGetDouble(d, DEAL_COMMISSION) + HistoryDealGetDouble(d, DEAL_FEE);
      if(HistoryDealGetInteger(d, DEAL_MAGIC) == InpMagic)
      {
         if(entry == DEAL_ENTRY_IN) trades++;
         pnl += v;
      }
      else if(entry != DEAL_ENTRY_IN && HistoryDealGetString(d, DEAL_SYMBOL) == _Symbol)   // closed on this symbol by hand, say
      {
         int k = ArraySize(otherPos);
         ArrayResize(otherPos, k + 1);
         ArrayResize(otherPnl, k + 1);
         otherPos[k] = HistoryDealGetInteger(d, DEAL_POSITION_ID);
         otherPnl[k] = v;
      }
   }
   for(int i = 0; i < ArraySize(otherPos); i++)
   {
      long magic;
      if(!AutoEntryMagic(otherPos[i], magic)) return false;
      if(magic == InpMagic) pnl += otherPnl[i];
   }
   return true;
}

// True once today's P/L reaches the daily stop (InpDailyStopPct of the balance).
bool AutoDailyStopHit()
{
   int trades;
   double pnl;
   if(!AutoToday(trades, pnl)) return false;
   return pnl <= -InpDailyStopPct / 100.0 * AccountInfoDouble(ACCOUNT_BALANCE);
}

//+------------------------------------------------------------------+
//| Placing a signal                                                 |
//+------------------------------------------------------------------+
// The half and TP levels of a trade in at p.first with the SL p.sl (p.risk between them, above 0): the exits of the
// setup the file sends (format 2: Groups.mqh's SetupLevels, the app's replay); under format 1 the inputs'. False with
// `why` when the setup's exits aren't known (AutoPlace's step 1 has already refused those).
bool AutoPlanLevels(int dir, CopyPlan &p, string &why)
{
   if(g_feedHead.format != 2)   // the inputs are the setup, as in copier 1.00
   {
      p.half = InpHalfAtR > 0 ? AutoNormPrice(p.first + dir * p.risk * InpHalfAtR) : 0;
      p.tp = AutoNormPrice(p.first + dir * p.risk * InpTargetR);
      p.own = false;
      return true;
   }
   double half, tp;
   if(!SetupLevels(dir, p.first, p.sl, g_feedHead.exits, half, tp, p.tp1, p.tpLast))
   {
      why = GroupSetupKnown(g_feedHead.entry, g_feedHead.exits) ? "the price was already past the group's TPs"
                                                               : "Gold Signals sent a setup this copier doesn't know: update the copier";
      return false;
   }
   p.own = g_feedHead.exits == "group" && (p.tp1 > 0 || p.tpLast > 0);
   p.half = half > 0 ? AutoNormPrice(half) : 0;   // 0: no half step ("all1")
   p.tp = AutoNormPrice(tp);
   return true;
}

// The signal's levels, at its limit (the first price of its range), or false with `why` when it can't be traded as
// written.
bool AutoPlan(const FeedSignal &s, CopyPlan &p, string &why)
{
   if(s.dir == 0) { why = "it isn't a buy or a sell"; return false; }
   p.tp1 = s.tp1 > 0 ? AutoNormPrice(s.tp1) : 0;
   p.tpLast = s.tpLast > 0 ? AutoNormPrice(s.tpLast) : 0;
   p.own = false;
   p.first = AutoNormPrice(s.dir > 0 ? MathMax(s.lo, s.hi) : MathMin(s.lo, s.hi));
   p.sl = AutoNormPrice(s.sl);
   p.risk = (p.first - p.sl) * s.dir;
   if(p.first <= 0 || p.sl <= 0 || p.risk <= 0)
   {
      why = s.dir > 0 ? "its SL isn't below its entry" : "its SL isn't above its entry";
      return false;
   }
   return AutoPlanLevels(s.dir, p, why);
}

// The setup's market entry: the plan moved to `price` (the ask for a buy, the bid for a sell), with its levels and
// its risk from there. False with `why` when the price is at or past the SL.
bool AutoPlanAt(int dir, double price, CopyPlan &p, string &why)
{
   p.first = AutoNormPrice(price);
   p.risk = (p.first - p.sl) * dir;
   if(p.first <= 0 || p.risk <= 0) { why = "the price was already past the SL"; return false; }
   return AutoPlanLevels(dir, p, why);
}

// The group's own TPs with a lot too small to close half of (as AutoHalfStep splits it: two parts of at least the
// minimum lot): there's no half step, and all of it closes at their first TP.
void AutoOwnWhole(CopyPlan &p, double lots)
{
   if(!p.own || p.half <= 0 || lots <= 0) return;
   double minLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   if(step <= 0) step = minLot;
   double part = step > 0 ? MathFloor(lots / 2 / step + 1e-9) * step : 0;
   if(part >= minLot - 1e-9 && lots - part >= minLot - 1e-9) return;
   p.tp = p.half;
   p.half = 0;
}

// The lot for a signal: InpRiskPct of the balance lost from the limit to the SL, worked out with the symbol's own
// profit maths (OrderCalcProfit), so a contract that isn't 100 oz, or an account not in USD, is handled. 0 with `why`
// when it can't be placed.
double AutoLot(int dir, double price, double sl, string &why)
{
   double minLot  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double maxLot  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   double step    = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double balance = AccountInfoDouble(ACCOUNT_BALANCE);
   if(minLot <= 0 || step <= 0 || balance <= 0) { why = "couldn't read the lot sizes or the balance"; return 0; }

   double pnl = 0;
   ResetLastError();
   if(!OrderCalcProfit(dir > 0 ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, _Symbol, 1.0, price, sl, pnl) || pnl >= 0)
   {
      why = StringFormat("couldn't work out the loss at the SL (error %d)", GetLastError());
      return 0;
   }
   double lossPerLot = -pnl;

   double cap = InpMaxLot;
   if(maxLot > 0 && maxLot < cap) cap = maxLot;
   cap = MathFloor(cap / step + 1e-9) * step;
   if(cap < minLot - 1e-9)
   {
      why = StringFormat("the smallest lot, %s, is over the max lot %s", AutoLots(minLot), AutoNum(InpMaxLot));
      return 0;
   }

   double lots = MathFloor(balance * InpRiskPct / 100.0 / lossPerLot / step + 1e-9) * step;
   if(lots > cap) lots = cap;
   if(lots < minLot - 1e-9)
   {
      double minLoss = lossPerLot * minLot;
      double pct = minLoss / balance * 100.0;
      if(pct > InpMinLotCeilPct + 1e-9)
      {
         why = StringFormat("%s lot risks %s (%.1f%%), over the %s%% limit", AutoLots(minLot), AutoMoney(minLoss), pct,
                            AutoNum(InpMinLotCeilPct));
         return 0;
      }
      lots = minLot;
   }
   return NormalizeDouble(lots, AutoVolDigits());
}

bool AutoGone(ulong ticket)
{
   for(int i = ArraySize(g_gone) - 1; i >= 0; i--)
      if(g_gone[i] == ticket) return true;
   return false;
}

// Whether an order's or trade's comment says it was placed for this signal of the file's group. Under format 1 the id
// decides, as today. Under format 2 the comment's key must be the group's; copier 1.00's comment, without a key,
// counts for a signal posted before this copier first read format 2, unless its order was given another group.
bool AutoTagIsSignal(const FeedSignal &s, ulong ticket, string comment)
{
   if(AutoTagId(comment) != s.id) return false;
   if(g_feedGroupKey == "") return true;
   string key = AutoTagGroup(comment);
   if(key != "") return key == g_feedGroupKey;
   if(!GroupLegacyApplies(s.postedUtc, AutoV2())) return false;
   string given = AutoTicketGroup(ticket);
   return given == "" || given == g_feedGroupKey;
}

// An order or open trade of the EA's for this signal, by its comment: found when the reply to the order was lost
// (a timeout) or MT5 stopped before the EA saved its ticket. 0 when there's none.
ulong AutoFindByTag(const FeedSignal &s)
{
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket == 0 || AutoGone(ticket) || OrderGetInteger(ORDER_MAGIC) != InpMagic) continue;
      if(AutoTagIsSignal(s, ticket, OrderGetString(ORDER_COMMENT))) return ticket;
   }
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) == 0 || PositionGetInteger(POSITION_MAGIC) != InpMagic) continue;
      ulong pid = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
      if(AutoTagIsSignal(s, pid, PositionGetString(POSITION_COMMENT))) return pid;
   }
   return 0;
}

// Saves what the EA needs to manage the order placed for a signal, then marks the signal done.
void AutoRemember(const FeedSignal &s, const CopyPlan &p, ulong ticket, datetime untilUtc)
{
   GlobalVariableSet(AutoTicketName("I", ticket), (double)s.id);
   if(g_feedGroupKey != "") GlobalVariableSet(AutoTicketName("G", ticket), GroupKeyNum(g_feedGroupKey));
   GlobalVariableSet(AutoTicketName("X", ticket), (double)untilUtc);
   GlobalVariableSet(AutoTicketName("L", ticket), p.half);
   GlobalVariableSet(AutoTicketName("E", ticket), InpCloseHours > 0 ? (double)(s.postedUtc + InpCloseHours * 3600) : 0.0);
   GlobalVariableSet(AutoSignalName("O", s.id), (double)ticket);
   GlobalVariableSet(AutoSignalName("S", s.id), s.revNum);
   GlobalVariablesFlush();
}

// The setup's market entry already in MT5 but not remembered: the reply to the order was lost (a timeout) and this is
// the next try, perhaps past the 5 minutes, or MT5 stopped before the EA saved its ticket. When AutoFindByTag finds
// it, it's remembered with its levels from where it filled (its trade's open price, as AutoPlanAt works them out when
// it places one; the signal's own levels while it's still an order) and recorded as placed, so it's managed to the end
// and the app never places it a second time. False when it isn't there, or the signal gives no levels.
bool AutoRememberFound(const FeedSignal &s, datetime untilUtc)
{
   ulong found = AutoFindByTag(s);
   if(found == 0) return false;
   CopyPlan p;
   string why;
   if(!AutoPlan(s, p, why)) return false;
   double lots = 0, fill = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) == 0 || (ulong)PositionGetInteger(POSITION_IDENTIFIER) != found) continue;
      fill = PositionGetDouble(POSITION_PRICE_OPEN);
      lots = PositionGetDouble(POSITION_VOLUME);
      CopyPlan at = p;
      if(fill > 0 && AutoPlanAt(s.dir, fill, at, why)) p = at;
      break;
   }
   if(lots <= 0 && OrderSelect(found)) lots = OrderGetDouble(ORDER_VOLUME_CURRENT);   // still an order
   AutoOwnWhole(p, lots);
   AutoRemember(s, p, found, untilUtc);
   string side = s.dir > 0 ? "BUY" : "SELL";
   RecordAdd(s.id, "placed", found, lots, fill > 0 ? fill : p.first,
             StringFormat("%s at the market (the setup's entry): it was already in MT5", side));
   AutoPush(StringFormat("Signal %I64d: %s %s @%s at the market (the setup's entry): it was already in MT5", s.id, side,
                         AutoLots(lots), Px(fill > 0 ? fill : p.first)));
   AutoSetLast(StringFormat("signal %I64d %s: found in MT5 #%I64u", s.id, side, found));
   PrintFormat("Auto trade: signal %I64d already has order #%I64u", s.id, found);
   return true;
}

// Sends the limit. The expiry is the end of the signal's hour when the broker takes expiry times, else none (the EA
// deletes it then). Asked again without the expiry, or with the "return" filling, when the broker refuses those.
bool AutoSendLimit(int dir, double lots, const CopyPlan &p, datetime untilUtc, string tag)
{
   bool specified = (SymbolInfoInteger(_Symbol, SYMBOL_EXPIRATION_MODE) & SYMBOL_EXPIRATION_SPECIFIED) != 0;
   bool returnFill = false;
   for(int attempt = 0; attempt < 3; attempt++)
   {
      ENUM_ORDER_TYPE_TIME tt = specified ? ORDER_TIME_SPECIFIED : ORDER_TIME_GTC;
      datetime exp = specified ? untilUtc + GmtOffset() : 0;
      bool ok = dir > 0 ? g_trade.BuyLimit(lots, p.first, _Symbol, p.sl, p.tp, tt, exp, tag)
                        : g_trade.SellLimit(lots, p.first, _Symbol, p.sl, p.tp, tt, exp, tag);
      uint rc = g_trade.ResultRetcode();
      if(ok && AutoDone(rc)) return true;
      if(rc == TRADE_RETCODE_INVALID_EXPIRATION && specified) specified = false;
      else if(rc == TRADE_RETCODE_INVALID_FILL && !returnFill) { returnFill = true; g_trade.SetTypeFilling(ORDER_FILLING_RETURN); }
      else return false;
   }
   return false;
}

// Places the signal if every check passes: PLACE_DONE, PLACE_WAIT (with `why`, and `retry` seconds before the next
// try when the server refused) or PLACE_SKIP (with `why`). Runs under the signal's lock.
int AutoPlace(const FeedSignal &s, string &why, int &retry)
{
   why = "";
   retry = 0;
   // 1. Auto trade is on (and this EA is the one chosen in the app), the app reads the group whose EA is in use, the
   // inputs are usable, and MT5 lets the EA trade
   if(!AutoIsOn()) { why = AutoSwitchOn() ? ChoiceWhy() : AUTO_OFF; return PLACE_WAIT; }
   if(!FeedHeadPlaces(g_feedHead, why)) return PLACE_WAIT;   // the file's groups don't match, or its setup is unknown
   if(!AutoInputsOk(why)) return PLACE_WAIT;
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)) { why = "Algo Trading is off in MT5 (the toolbar button)"; return PLACE_WAIT; }
   if(!MQLInfoInteger(MQL_TRADE_ALLOWED)) { why = "\"Allow Algo Trading\" is off in the EA's settings"; return PLACE_WAIT; }
   if(!g_tester && !TerminalInfoInteger(TERMINAL_CONNECTED)) { why = "MT5 isn't connected to the broker"; return PLACE_WAIT; }
   // The setup's market entry only within MARKET_WITHIN_SECS of the post: later it would be another trade than the one
   // the app replayed, so it's skipped. But first, one that went through although its reply was lost is found (MT5 is
   // connected by now, so its lists of orders and trades are loaded): it's placed, not too late
   bool setupMarket = g_feedHead.format == 2 && g_feedHead.entry == "market";
   datetime now = UtcNow();
   if(setupMarket && AutoRememberFound(s, s.postedUtc + InpFillMinutes * 60)) return PLACE_DONE;
   if(setupMarket && MarketTooLate(s.postedUtc, now))
   {
      why = "not placed within 5 min of the post: too late to enter at the market";
      return PLACE_SKIP;
   }
   // 2. The signal can be traded, and the price isn't past its SL
   CopyPlan p;
   if(!AutoPlan(s, p, why)) return PLACE_SKIP;
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t) || t.bid <= 0 || t.ask <= 0) { why = "no price from the broker"; return PLACE_WAIT; }
   int dir = s.dir;
   if(dir > 0 ? t.bid <= p.sl : t.ask >= p.sl) { why = "the price was already past the SL"; return PLACE_SKIP; }
   // 3. The setup's market entry: at the market now, its levels and lot from that price. Else (the setup's limit, or
   // the inputs under format 1) at the market when the price is already at or past the limit, else the limit
   bool market = setupMarket || (dir > 0 ? t.ask <= p.first : t.bid >= p.first);
   if(setupMarket && !AutoPlanAt(dir, dir > 0 ? t.ask : t.bid, p, why)) return PLACE_SKIP;
   datetime until = s.postedUtc + InpFillMinutes * 60;
   if(market)
   {
      double spread = t.ask - t.bid;
      if(spread > InpMaxSpread + 1e-9) { why = StringFormat("spread $%.2f > $%.2f, for a fill at the market", spread, InpMaxSpread); return PLACE_WAIT; }
   }
   else
   {
      double gap = dir > 0 ? t.ask - p.first : p.first - t.bid;
      double level = (double)MathMax(SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL), SymbolInfoInteger(_Symbol, SYMBOL_TRADE_FREEZE_LEVEL)) * _Point;
      if(level > 0 && gap <= level) { why = StringFormat("the price is within the broker's stop level ($%s) of the limit", DoubleToString(level, 2)); return PLACE_WAIT; }
      if(until - now < 60) { why = "less than a minute of its hour was left"; return PLACE_WAIT; }
   }
   // 4. Trades open or waiting. On a netting account any position on the symbol would merge with the new trade.
   bool netting = !AutoHedging();
   int open = AutoPendingCount();
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) == 0) continue;
      if(netting && PositionGetString(POSITION_SYMBOL) == _Symbol)
      {
         why = StringFormat("a trade is already open on %s (netting account)", _Symbol);
         return PLACE_WAIT;
      }
      if(PositionGetInteger(POSITION_MAGIC) == InpMagic) open++;
   }
   int most = netting ? 1 : InpMaxTrades;
   if(open >= most) { why = StringFormat("%d EA trade%s open or waiting already (most %d)", open, open == 1 ? "" : "s", most); return PLACE_WAIT; }
   // 5. Trades today (filled, or waiting to), 6. the daily stop
   int trades;
   double pnl;
   if(!AutoToday(trades, pnl)) { why = "couldn't read today's trade history"; return PLACE_WAIT; }
   trades += AutoPendingCount();
   if(trades >= InpMaxTradesDay) { why = StringFormat("%d EA trades today already (most %d)", trades, InpMaxTradesDay); return PLACE_WAIT; }
   double stop = InpDailyStopPct / 100.0 * AccountInfoDouble(ACCOUNT_BALANCE);
   if(pnl <= -stop)
   {
      why = StringFormat("daily stop: today's P/L is %s, the stop is %s (%s%% of the balance)", AutoMoney(pnl), AutoMoney(-stop),
                         AutoNum(InpDailyStopPct));
      return PLACE_WAIT;
   }
   // 7. The lot
   double lots = AutoLot(dir, p.first, p.sl, why);
   if(lots <= 0) return PLACE_WAIT;
   AutoOwnWhole(p, lots);
   // 8. Not placed already: by another chart a moment ago, or before MT5 stopped
   ulong found = AutoFindByTag(s);
   if(found > 0)
   {
      AutoRemember(s, p, found, until);
      PrintFormat("Auto trade: signal %I64d already has order #%I64u", s.id, found);
      return PLACE_DONE;
   }

   AutoTradeSetup();
   string tag = AutoTag(s.id);
   bool sent = market ? (dir > 0 ? g_trade.Buy(lots, _Symbol, 0, p.sl, p.tp, tag) : g_trade.Sell(lots, _Symbol, 0, p.sl, p.tp, tag))
                      : AutoSendLimit(dir, lots, p, until, tag);
   ulong ticket = g_trade.ResultOrder();
   if(!sent || !AutoDone(g_trade.ResultRetcode()) || ticket == 0)
   {
      // A reply lost on the way (a timeout) can hide an order that went through: then it's placed, and managed.
      found = AutoFindByTag(s);
      if(found == 0)
      {
         why = "the broker refused the order: " + AutoFail();
         retry = AutoBackoffCode(g_trade.ResultRetcode()) ? AUTO_BACKOFF : AUTO_RETRY;
         return PLACE_WAIT;
      }
      PrintFormat("Auto trade: the order reported %s, but it's there: #%I64u", AutoFail(), found);
      ticket = found;
   }
   AutoRemember(s, p, ticket, until);

   string side = dir > 0 ? "BUY" : "SELL";
   string levels = StringFormat("SL %s, TP %s", Px(p.sl), Px(p.tp));
   if(market)
   {
      double fill = g_trade.ResultPrice() > 0 ? g_trade.ResultPrice() : (dir > 0 ? t.ask : t.bid);
      if(setupMarket)
      {
         RecordAdd(s.id, "placed", ticket, lots, fill, StringFormat("%s at the market (the setup's entry)", side));
         AutoPush(StringFormat("Signal %I64d: %s %s @%s at the market (the setup's entry), %s", s.id, side, AutoLots(lots),
                               Px(fill), levels));
      }
      else
      {
         RecordAdd(s.id, "placed", ticket, lots, fill, StringFormat("%s at the market: the price was past the limit %s", side, Px(p.first)));
         AutoPush(StringFormat("Signal %I64d: %s %s @%s at the market (past the limit %s), %s", s.id, side, AutoLots(lots), Px(fill),
                               Px(p.first), levels));
      }
      AutoSetLast(StringFormat("signal %I64d %s: filled at the market #%I64u", s.id, side, ticket));
   }
   else
   {
      RecordAdd(s.id, "placed", ticket, lots, p.first, StringFormat("%s limit until %s", side, AutoHm(until)));
      AutoPush(StringFormat("Signal %I64d: %s limit %s @%s, %s, until %s", s.id, side, AutoLots(lots), Px(p.first), levels,
                            AutoHm(until)));
      AutoSetLast(StringFormat("signal %I64d %s: limit placed #%I64u", s.id, side, ticket));
   }
   return PLACE_DONE;
}

// The global variables that say what was done with a signal: `revKey` the rev the EA acted on (GGC_S_), `orderKey`
// the ticket of its order (GGC_O_). Its group's names; or copier 1.00's, without a key, for a signal posted before
// this copier first read format 2 (GroupLegacyApplies) that has 1.00's names and not yet its group's: what 1.00
// placed or skipped in the last hour isn't placed again. 1.00's order, once given another group (AutoGroupAdopt),
// isn't this signal's. Under format 1 the names are 1.00's, as today.
void AutoSignalKeys(const FeedSignal &s, string &revKey, string &orderKey)
{
   revKey = AutoSignalName("S", s.id);
   orderKey = AutoSignalName("O", s.id);
   if(g_feedGroupKey == "" || GlobalVariableCheck(revKey) || GlobalVariableCheck(orderKey)) return;
   if(!GroupLegacyApplies(s.postedUtc, AutoV2())) return;
   string oldRev = AutoGroupSignalName("S", "", s.id);
   string oldOrder = AutoGroupSignalName("O", "", s.id);
   if(!GlobalVariableCheck(oldRev) && !GlobalVariableCheck(oldOrder)) return;
   string given = AutoTicketGroup((ulong)AutoGetNum(oldOrder, 0));
   if(given != "" && given != g_feedGroupKey) return;
   revKey = oldRev;
   orderKey = oldOrder;
}

// What a signal needs now. `ticket` is the order placed for it (0 if none); `revKey` and `orderKey` are its names
// (AutoSignalKeys).
int AutoTodo(const FeedSignal &s, ulong &ticket, string &revKey, string &orderKey)
{
   AutoSignalKeys(s, revKey, orderKey);
   bool same = GlobalVariableCheck(revKey) && MathAbs(GlobalVariableGet(revKey) - s.revNum) < 0.5;
   ticket = (ulong)AutoGetNum(orderKey, 0);
   bool waiting = ticket > 0 && OrderSelect(ticket);
   if(s.state != "ok") return waiting ? TODO_CANCEL : TODO_NONE;
   if(same) return TODO_NONE;
   if(waiting) return TODO_REPLACE;
   if(ticket > 0) return TODO_KEEP;
   return TODO_PLACE;
}

// The wait state of a signal of the file's group
int AutoWaitIndex(long id)
{
   int n = ArraySize(g_waits);
   for(int i = 0; i < n; i++)
      if(g_waits[i].id == id && g_waits[i].group == g_feedGroupKey) return i;
   ArrayResize(g_waits, n + 1);
   g_waits[n].id = id;
   g_waits[n].group = g_feedGroupKey;
   g_waits[n].why = "";
   g_waits[n].retryAt = 0;
   return n;
}

// A signal that can't be placed yet: each new reason is recorded once, not every second.
void AutoNotPlaced(const FeedSignal &s, string why, int retry)
{
   int k = AutoWaitIndex(s.id);
   if(retry > 0) g_waits[k].retryAt = TimeLocal() + retry;
   if(g_waits[k].why == why) return;
   g_waits[k].why = why;
   RecordAdd(s.id, "not_placed", 0, 0, 0, why);
   if(why != AUTO_OFF) Print(StringFormat("Auto trade: signal %I64d not placed yet: %s", s.id, why));
   AutoSetLast(StringFormat("signal %I64d %s: not placed: %s", s.id, s.dir > 0 ? "BUY" : "SELL", why));
}

void AutoCopyLocked(const FeedSignal &s)
{
   ulong ticket;
   string revKey, orderKey;
   int todo = AutoTodo(s, ticket, revKey, orderKey);
   if(todo == TODO_NONE) return;
   if(todo == TODO_CANCEL)
   {
      string detail = s.state == "skip" ? "you marked it not taken in the app"
                    : s.state == "app" ? "you placed it from the app"
                    : "the group deleted it, or it's no longer read as a signal";
      if(AutoDeleteOrder(ticket, "cancelled", detail)) AutoSetFlag(orderKey, 0);
      return;
   }
   if(todo == TODO_KEEP)   // filled, or deleted by hand, before the signal changed: the trade keeps its own levels
   {
      AutoSetFlag(revKey, s.revNum);
      PrintFormat("Auto trade: signal %I64d changed after its order #%I64u was filled or deleted: left as it is", s.id, ticket);
      return;
   }
   if(todo == TODO_REPLACE)
   {
      if(!AutoDeleteOrder(ticket, "cancelled", "the signal changed: placing the new one")) return;
      AutoSetFlag(orderKey, 0);
   }
   string why;
   int retry;
   int r = AutoPlace(s, why, retry);
   if(r == PLACE_WAIT) { AutoNotPlaced(s, why, retry); return; }
   if(r == PLACE_SKIP)   // this copier's decision: its group's names from now on, as AutoRemember's
   {
      AutoSetFlag(AutoSignalName("O", s.id), 0);
      AutoSetFlag(AutoSignalName("S", s.id), s.revNum);
      RecordAdd(s.id, "skipped", 0, 0, 0, why);
      AutoPush(StringFormat("Signal %I64d not traded: %s", s.id, why));
      AutoSetLast(StringFormat("signal %I64d: not traded: %s", s.id, why));
   }
}

// One signal from the app's file: placed, replaced or cancelled as it needs, under its lock so two charts never act
// on it at once.
void AutoCopyOne(const FeedSignal &s)
{
   ulong ticket;
   string revKey, orderKey;
   int todo = AutoTodo(s, ticket, revKey, orderKey);   // a first look without the lock: most seconds there's nothing to do
   if(todo == TODO_NONE) return;
   if(todo == TODO_PLACE)
   {
      int k = AutoWaitIndex(s.id);
      if(TimeLocal() < g_waits[k].retryAt) return;   // backing off after the broker refused
   }
   string lock = AutoSignalName("P", s.id);
   double stamp;
   if(!AutoLockTrade(lock, stamp)) return;   // another chart is acting on it right now
   AutoCopyLocked(s);
   AutoUnlockTrade(lock, stamp);
}

// Every second: each signal in the app's file posted within the last InpFillMinutes. Older ones are left alone:
// their hour is over.
void AutoCopy()
{
   if(InpMagic <= 0 || !AutoLoggedIn()) return;
   datetime now = UtcNow();
   int n = ArraySize(g_feed);
   for(int i = 0; i < n; i++)
   {
      if(g_tester && g_feed[i].postedUtc > now) continue;   // not posted yet in the test
      if(now >= g_feed[i].postedUtc + InpFillMinutes * 60) continue;
      AutoCopyOne(g_feed[i]);
   }
}

//+------------------------------------------------------------------+
//| Managing the EA's trades                                         |
//+------------------------------------------------------------------+
// The half step's state (HALF_*). An unknown value counts as reached-but-not-split, which re-checks the volume.
int AutoHalfFlag(ulong pid)
{
   string key = AutoTicketName("H", pid);
   if(!GlobalVariableCheck(key)) return HALF_NONE;
   int h = (int)MathRound(GlobalVariableGet(key));
   return h >= HALF_CLOSED && h <= HALF_REACHED ? h : HALF_REACHED;
}

// Where the selected position closes half: saved when it was placed, with the setup it was placed with (a saved 0 is
// no half step: "all1"). Only when nothing was saved, the inputs' share of the way to its TP.
double AutoLevel(ulong pid)
{
   string key = AutoTicketName("L", pid);
   if(GlobalVariableCheck(key)) return GlobalVariableGet(key);
   double tp = PositionGetDouble(POSITION_TP), open = PositionGetDouble(POSITION_PRICE_OPEN);
   if(InpHalfAtR <= 0 || tp <= 0) return 0;
   return AutoNormPrice(open + (tp - open) * InpHalfAtR / InpTargetR);
}

// When the selected position is closed, UTC: saved when it was placed, else InpCloseHours after it opened. 0 = never.
datetime AutoCloseTime(ulong pid)
{
   string key = AutoTicketName("E", pid);
   if(GlobalVariableCheck(key)) return (datetime)(long)GlobalVariableGet(key);
   if(InpCloseHours <= 0) return 0;
   return (datetime)PositionGetInteger(POSITION_TIME) - GmtOffset() + InpCloseHours * 3600;
}

bool AutoSlAtEntry() { return MathAbs(PositionGetDouble(POSITION_SL) - PositionGetDouble(POSITION_PRICE_OPEN)) < 2 * _Point; }

bool AutoBuy() { return (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY; }

// The selected position's gain now, in $ per oz: bid - open for a buy, open - ask for a sell. False with no price.
bool AutoGain(double &gain)
{
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t) || t.bid <= 0 || t.ask <= 0) return false;
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   gain = AutoBuy() ? t.bid - open : open - t.ask;
   return true;
}

// The price has reached the selected position's half level: the bid for a buy, the ask for a sell (where it closes).
bool AutoAtLevel(double level)
{
   MqlTick t;
   if(level <= 0 || !SymbolInfoTick(_Symbol, t) || t.bid <= 0 || t.ask <= 0) return false;
   return AutoBuy() ? t.bid >= level : t.ask <= level;
}

// Saves "half level reached" for a trade (flushed to disk), under the trade's lock so it never overwrites a later
// state another chart has just saved. False when another chart holds the lock (try again next call).
bool AutoSetReached(ulong pid)
{
   string lock = AutoTicketName("M", pid);
   double stamp;
   if(!AutoLockTrade(lock, stamp)) return false;
   if(AutoHalfFlag(pid) == HALF_NONE) AutoSetFlag(AutoTicketName("H", pid), HALF_REACHED);
   AutoUnlockTrade(lock, stamp);
   return true;
}

// The first touch of the half level is remembered at once, before anything that could stop the step (Algo Trading
// off, no connection, MT5 closing), so the step still happens if the price falls back before it can.
void AutoTrigger(ulong pid)
{
   if(AutoHalfFlag(pid) != HALF_NONE || AutoSlAtEntry()) return;
   if(AutoAtLevel(AutoLevel(pid))) AutoSetReached(pid);
}

// Once per trade per session, for the selected position: if it's older than this chart's watch, the EA may have
// been off when it reached its half level. Its minute bars since the open tell; if so, the step is marked reached.
void AutoRecover(ulong pid, int k)
{
   if(g_autoTrades[k].checked) return;
   double level = AutoLevel(pid);
   if(level <= 0 || AutoHalfFlag(pid) != HALF_NONE || AutoSlAtEntry()) { g_autoTrades[k].checked = true; return; }

   datetime opened = (datetime)PositionGetInteger(POSITION_TIME);
   datetime now = TimeCurrent();
   datetime from = opened - opened % 60 + 60;   // whole minutes after the open: the open's own minute started before it
   if(now - opened < 60 || from >= now) { g_autoTrades[k].checked = true; return; }   // just opened: watched from the start

   MqlRates r[];
   ArraySetAsSeries(r, false);
   int n = CopyRates(_Symbol, PERIOD_M1, from, now, r);
   bool complete = n > 0 && r[n - 1].time >= now - 180;
   if(!complete)   // minute bars still loading after a restart: again next call, for up to 2 minutes
   {
      if(g_autoTrades[k].loadingSince == 0) g_autoTrades[k].loadingSince = TimeLocal();
      if(TimeLocal() - g_autoTrades[k].loadingSince < 120) return;
   }
   if(n <= 0)
   {
      g_autoTrades[k].checked = true;
      PrintFormat("Auto trade: no minute bars to check whether #%I64u reached %s while the EA was off", pid, Px(level));
      return;
   }

   bool buy = AutoBuy();
   bool reached = false;
   for(int i = 0; i < n && !reached; i++)   // bars are bid prices; a sell closes at the ask, so the bar's spread is added
      reached = buy ? r[i].high >= level + 0.20 : r[i].low + r[i].spread * _Point <= level - 0.20;   // a margin over bar noise
   if(!reached) { g_autoTrades[k].checked = true; return; }
   if(!AutoSetReached(pid)) return;   // another chart holds the lock: again next call
   g_autoTrades[k].checked = true;
   PrintFormat("Auto trade: #%I64u reached %s while the EA was off: finishing its half step now", pid, Px(level));
}

// What the selected position needs now: 2 the time close, 1 the half step, 0 nothing.
int AutoDue(ulong pid)
{
   datetime closeAt = AutoCloseTime(pid);
   if(closeAt > 0 && UtcNow() >= closeAt) return 2;
   double level = AutoLevel(pid);
   if(level <= 0) return 0;
   int h = AutoHalfFlag(pid);
   if(h == HALF_DONE || AutoSlAtEntry()) return 0;
   if(h != HALF_NONE) return 1;   // reached before: finish it, wherever the price is now
   return AutoAtLevel(level) ? 1 : 0;
}

// "Signal 812 BUY @4185.00", naming the selected position in its pushes
string AutoLabel()
{
   ulong pid = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
   long id = AutoTicketSignal(pid, PositionGetString(POSITION_COMMENT));
   string side = StringFormat("%s @%s", AutoBuy() ? "BUY" : "SELL", Px(PositionGetDouble(POSITION_PRICE_OPEN)));
   return id > 0 ? StringFormat("Signal %I64d %s", id, side) : side;
}

long AutoPositionSignal(ulong pid) { return AutoTicketSignal(pid, PositionGetString(POSITION_COMMENT)); }

// Closes the selected position at its time. `send` is false while the schedule says the market is closed (no
// request then); after a refusal that takes time to clear it waits AUTO_BACKOFF seconds; otherwise it tries again
// next call. One push when it has closed, and one when it can't: told at once for a closed market or a back-off
// refusal, after 30 s of failures otherwise, so a one-off requote that works a second later isn't pushed.
void AutoCloseAtTime(ulong ticket, ulong pid, int k, string label, bool send, bool sessionOpen)
{
   bool buy = AutoBuy();
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   double vol = PositionGetDouble(POSITION_VOLUME);
   string reason = "the market is closed";
   bool tell = !sessionOpen;
   if(send)
   {
      AutoTradeSetup();
      if(g_trade.PositionClose(ticket) && AutoDone(g_trade.ResultRetcode()))
      {
         g_autoTrades[k].closeFailSince = 0;
         string sent = AutoTicketName("C", pid);
         if(GlobalVariableCheck(sent)) return;   // pushed already (an earlier part of the close)
         AutoSetFlag(sent, 1);
         double px = g_trade.ResultPrice() > 0 ? g_trade.ResultPrice() : SymbolInfoDouble(_Symbol, buy ? SYMBOL_BID : SYMBOL_ASK);
         string pips = Pips((px - open) * (buy ? 1 : -1));
         RecordAdd(AutoPositionSignal(pid), "closed", pid, vol, px, StringFormat("closed %d h after the signal: %s pips", InpCloseHours, pips));
         AutoPush(label + StringFormat(": Closed %d h after the signal: %s pips", InpCloseHours, pips));
         return;
      }
      reason = AutoReason();
      AutoBackoff(k);
      datetime now = TimeLocal();
      if(g_autoTrades[k].closeFailSince == 0) g_autoTrades[k].closeFailSince = now;
      tell = tell || AutoBackoffCode(g_trade.ResultRetcode()) || now - g_autoTrades[k].closeFailSince >= 30;
   }
   AutoWarn("close " + (string)ticket, StringFormat("Auto trade: couldn't close #%I64u %d h after its signal (%s): trying again",
                                                  ticket, InpCloseHours, reason));
   if(tell && AutoClaim(AutoTicketName("F", pid)))
      AutoPush(label + StringFormat(": can't close %d h after the signal (%s), retrying", InpCloseHours, reason));
}

// 1 when the position is already smaller than its entry (half closed before, perhaps while MT5 stopped mid-step),
// 0 when it isn't, -1 when its deals can't be read. Tries a few times: history can lag right after a restart.
int AutoReduced(long positionId, double vol, double step)
{
   for(int attempt = 0; attempt < 3; attempt++)
   {
      if(attempt > 0) Sleep(200);
      if(!HistorySelectByPosition(positionId)) continue;
      double in = 0;
      int n = HistoryDealsTotal();
      for(int i = 0; i < n; i++)
      {
         ulong d = HistoryDealGetTicket(i);
         if(d > 0 && HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_IN) in += HistoryDealGetDouble(d, DEAL_VOLUME);
      }
      if(in > 0) return vol < in - step / 2 ? 1 : 0;
   }
   return -1;
}

// The half step on the selected position, once its half level was reached: while it's in profit, close half (when
// the volume splits into two lots of at least the minimum, and it hasn't been closed already) and move the SL to
// entry; at or past the entry, close it all at the market, as the SL at entry would have. It works from the trade's
// own state (GGC_H_, its SL, its volume against its entry), so after a restart or a refusal it finishes what's left,
// and never closes half twice.
void AutoHalfStep(ulong ticket, ulong pid, int k, string label)
{
   string key = AutoTicketName("H", pid);
   int h = AutoHalfFlag(pid);
   bool buy = AutoBuy();
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   double sl = PositionGetDouble(POSITION_SL);
   double tp = PositionGetDouble(POSITION_TP);
   double vol = PositionGetDouble(POSITION_VOLUME);
   long id = AutoPositionSignal(pid);
   double gain;
   if(!AutoGain(gain)) return;
   if(h == HALF_NONE && !AutoAtLevel(AutoLevel(pid))) return;   // not reached after all (the price moved before the lock)

   double halfLots = 0, halfPx = 0;
   if((h == HALF_NONE || h == HALF_REACHED) && gain > 0)
   {
      double minLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
      double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
      int reduced = AutoReduced((long)pid, vol, step);
      if(reduced < 0)
         AutoWarn("history " + (string)ticket, StringFormat("Auto trade: couldn't read #%I64u's deals: moving its SL to entry without closing half", ticket));
      if(reduced == 0 && step > 0 && minLot > 0 && vol >= 2 * minLot - 1e-9)
      {
         double half = NormalizeDouble(MathMax(MathFloor(vol / 2 / step + 1e-9) * step, minLot), AutoVolDigits());
         AutoTradeSetup();
         if(g_trade.ClosePart(ticket, half) && AutoDone(g_trade.ResultRetcode()))
         {
            h = HALF_CLOSED;
            halfLots = half;
            halfPx = g_trade.ResultPrice() > 0 ? g_trade.ResultPrice() : SymbolInfoDouble(_Symbol, buy ? SYMBOL_BID : SYMBOL_ASK);
            RecordAdd(id, "half", pid, halfLots, halfPx, StringFormat("closed half: %s pips", Pips((halfPx - open) * (buy ? 1 : -1))));
         }
         else
         {
            uint rc = g_trade.ResultRetcode();
            if(AutoBackoffCode(rc))
            {
               AutoBackoff(k);
               AutoWarn("half " + (string)ticket, StringFormat("Auto trade: couldn't close half of #%I64u: %s. Trying again in %d s.", ticket, AutoFail(), AUTO_BACKOFF));
               return;
            }
            bool hopeless = rc == TRADE_RETCODE_INVALID_VOLUME || rc == TRADE_RETCODE_LIMIT_VOLUME || rc == TRADE_RETCODE_INVALID_FILL;
            if(!hopeless && ++g_autoTrades[k].halfFails < AUTO_HALF_TRIES)
            {
               AutoWarn("half " + (string)ticket, StringFormat("Auto trade: couldn't close half of #%I64u: %s. Trying again.", ticket, AutoFail()));
               return;
            }
            PrintFormat("Auto trade: couldn't close half of #%I64u: %s. Moving its SL to entry without it.", ticket, AutoFail());
            h = HALF_NOSPLIT;
         }
      }
      else
         h = reduced == 1 ? HALF_CLOSED : HALF_NOSPLIT;
      AutoSetFlag(key, h);
   }

   // The SL is already past the entry (moved by hand): leave it.
   if(gain > 0 && (buy ? sl >= open - 2 * _Point : (sl > 0 && sl <= open + 2 * _Point)))
   {
      AutoSetFlag(key, HALF_DONE);
      if(h == HALF_CLOSED) AutoPush(label + ": Closed half (the SL was already past entry)");
      return;
   }

   AutoTradeSetup();
   if(gain <= 0)
   {
      // The half level was reached, but the price is back at or past the entry before the SL could move there (MT5
      // was closed, or the broker refused): close what's left now, as the SL at entry would have.
      double left = PositionGetDouble(POSITION_VOLUME);
      if(!g_trade.PositionClose(ticket) || !AutoDone(g_trade.ResultRetcode()))
      {
         AutoBackoff(k);
         AutoWarn("entry " + (string)ticket, StringFormat("Auto trade: couldn't close #%I64u at entry: %s. Trying again.", ticket, AutoFail()));
         return;
      }
      AutoSetFlag(key, HALF_DONE);
      double px = g_trade.ResultPrice() > 0 ? g_trade.ResultPrice() : SymbolInfoDouble(_Symbol, buy ? SYMBOL_BID : SYMBOL_ASK);
      string pips = Pips((px - open) * (buy ? 1 : -1));
      RecordAdd(id, "closed", pid, left, px, StringFormat("closed at %s pips: the SL couldn't be moved to entry in time", pips));
      AutoPush(label + StringFormat(": %s at %s pips (the SL couldn't be moved to entry in time)",
                                    h == HALF_CLOSED ? "Closed half, then the rest" : "Closed", pips));
      return;
   }

   // The broker refuses an SL closer to the price than its stop level: wait until the gain is past it (or the price
   // is back at the entry, which closes it above).
   double stopsLevel = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
   if(stopsLevel > 0 && gain <= stopsLevel)
   {
      AutoWarn("stops " + (string)ticket, StringFormat("Auto trade: #%I64u's SL waits until the price is more than the broker's stop level (%s) from the entry",
                                                     ticket, DoubleToString(stopsLevel, _Digits)));
      return;
   }
   bool moved = g_trade.PositionModify(ticket, AutoNormPrice(open), tp);
   uint rc = g_trade.ResultRetcode();
   if(!(moved && AutoDone(rc)) && rc != TRADE_RETCODE_NO_CHANGES)   // "no changes": it's at entry already
   {
      if(rc == TRADE_RETCODE_INVALID_STOPS) g_autoTrades[k].retryAt = TimeLocal() + 10;   // too close to the price for now
      else AutoBackoff(k);
      AutoWarn("sl " + (string)ticket, StringFormat("Auto trade: couldn't move #%I64u's SL to entry: %s. Trying again.", ticket, AutoFail()));
      return;
   }
   AutoSetFlag(key, HALF_DONE);
   if(h != HALF_CLOSED) RecordAdd(id, "half", pid, 0, open, "SL moved to entry (the lot can't be halved)");
   AutoPush(label + (h == HALF_CLOSED ? ": Closed half, SL to entry" : ": SL moved to entry"));
}

// Algo Trading is off while a trade needs the EA: push once (per trade, while MT5 runs). When only this chart's
// "Allow Algo Trading" is off another chart may manage it, so the push waits 30 s to see if the step gets done.
void AutoTellBlocked(ulong ticket, ulong pid, int k, string label)
{
   bool terminalOff = !TerminalInfoInteger(TERMINAL_TRADE_ALLOWED);
   string reason = terminalOff ? "Algo Trading is off in MT5" : "\"Allow Algo Trading\" is off in the EA's settings";
   AutoWarn("algo " + (string)ticket, StringFormat("Auto trade: can't manage #%I64u (%s): %s", ticket, label, reason));
   datetime now = TimeLocal();
   if(g_autoTrades[k].blockedSince == 0) g_autoTrades[k].blockedSince = now;
   if(!terminalOff && now - g_autoTrades[k].blockedSince < 30) return;
   if(AutoClaim(AutoTicketName("A", pid)))
      AutoPush(StringFormat("Can't manage %s: %s", label, reason));
}

void AutoManageOne(ulong ticket)
{
   if(!PositionSelectByTicket(ticket)) return;
   ulong pid = (ulong)PositionGetInteger(POSITION_IDENTIFIER);
   int k = AutoState(ticket);
   AutoRecover(pid, k);
   AutoTrigger(pid);
   int due = AutoDue(pid);
   if(due == 0) { g_autoTrades[k].blockedSince = 0; return; }

   string label = AutoLabel();
   if(!AutoAlgoAllowed()) { AutoTellBlocked(ticket, pid, k, label); return; }
   g_autoTrades[k].blockedSince = 0;
   if(!TerminalInfoInteger(TERMINAL_CONNECTED) && !g_tester) return;   // again when MT5 is back online
   if(TimeLocal() < g_autoTrades[k].retryAt) return;                   // backing off after a refusal
   // While the schedule says the market is closed, nothing is sent, except one request every 5 minutes in case the
   // schedule is wrong; a real "market closed" reply then backs off as usual.
   bool sessionOpen = AutoSessionOpen();
   bool send = sessionOpen || TimeLocal() >= g_autoTrades[k].scheduleTryAt;
   if(!send && due == 1)
   {
      AutoWarn("session " + (string)ticket, StringFormat("Auto trade: #%I64u's half step waits for the market to open", ticket));
      return;
   }

   string lock = AutoTicketName("M", pid);
   double stamp;
   if(!AutoLockTrade(lock, stamp)) return;   // another chart is acting on this trade right now
   if(!sessionOpen && send) g_autoTrades[k].scheduleTryAt = TimeLocal() + 300;
   // Read it again under the lock: another chart may have just acted on it.
   if(PositionSelectByTicket(ticket))
   {
      due = AutoDue(pid);
      if(due == 2)                AutoCloseAtTime(ticket, pid, k, label, send, sessionOpen);
      else if(due == 1 && send)   AutoHalfStep(ticket, pid, k, label);
   }
   AutoUnlockTrade(lock, stamp);
}

// Every tick and every second: each of the EA's trades on this symbol, whether Auto trade is ON or OFF.
void AutoManage()
{
   if(InpMagic <= 0 || !AutoLoggedIn()) return;   // magic 0 would be trades placed by hand
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0 || PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
      AutoManageOne(ticket);
   }
}

//+------------------------------------------------------------------+
//| What the broker did                                              |
//+------------------------------------------------------------------+
// The open price of a position, from its entry deal (0 if not found).
double AutoOpenPrice(long positionId)
{
   if(!HistorySelectByPosition(positionId)) return 0;
   int n = HistoryDealsTotal();
   for(int i = 0; i < n; i++)
   {
      ulong d = HistoryDealGetTicket(i);
      if(d > 0 && HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_IN) return HistoryDealGetDouble(d, DEAL_PRICE);
   }
   return 0;
}

// A limit of the EA's ended without the EA deleting it: expired at the broker, or deleted by hand.
void AutoOrderEnded(ulong ticket, bool expired)
{
   if(!HistoryOrderSelect(ticket)) return;
   if(HistoryOrderGetInteger(ticket, ORDER_MAGIC) != InpMagic || HistoryOrderGetString(ticket, ORDER_SYMBOL) != _Symbol) return;
   if(!AutoClaim(AutoTicketName("R", ticket))) return;   // recorded already: the EA deleted it, or another chart
   long id = AutoTicketSignal(ticket, HistoryOrderGetString(ticket, ORDER_COMMENT));
   ENUM_ORDER_TYPE type = (ENUM_ORDER_TYPE)HistoryOrderGetInteger(ticket, ORDER_TYPE);
   bool buy = type == ORDER_TYPE_BUY_LIMIT || type == ORDER_TYPE_BUY_STOP || type == ORDER_TYPE_BUY_STOP_LIMIT;
   double price = HistoryOrderGetDouble(ticket, ORDER_PRICE_OPEN);
   double lots = HistoryOrderGetDouble(ticket, ORDER_VOLUME_INITIAL);
   string detail = expired ? StringFormat("not filled within %d min of the signal", InpFillMinutes) : "deleted in MT5";
   RecordAdd(id, expired ? "expired" : "cancelled", ticket, lots, price, detail);
   AutoPush(StringFormat("%s: %s limit @%s %s", AutoSignalLabel(id, ticket), buy ? "BUY" : "SELL", Px(price),
                         expired ? "expired: " + detail : "deleted in MT5"));
}

// The broker filled or closed one of the EA's trades: recorded, and pushed once even with the EA on two charts. The
// EA's own closes (half, and at the time) record themselves.
void AutoOnTransaction(const MqlTradeTransaction &trans)
{
   if(InpMagic <= 0) return;
   if(trans.type == TRADE_TRANSACTION_HISTORY_ADD && trans.order > 0 &&
      (trans.order_state == ORDER_STATE_EXPIRED || trans.order_state == ORDER_STATE_CANCELED))
   {
      AutoOrderEnded(trans.order, trans.order_state == ORDER_STATE_EXPIRED);
      return;
   }
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0) return;
   ulong deal = trans.deal;
   if(!HistoryDealSelect(deal) || HistoryDealGetString(deal, DEAL_SYMBOL) != _Symbol) return;
   long entry = HistoryDealGetInteger(deal, DEAL_ENTRY);
   long reason = HistoryDealGetInteger(deal, DEAL_REASON);
   long magic = HistoryDealGetInteger(deal, DEAL_MAGIC);
   double price = HistoryDealGetDouble(deal, DEAL_PRICE);
   double vol = HistoryDealGetDouble(deal, DEAL_VOLUME);
   double dealSl = HistoryDealGetDouble(deal, DEAL_SL);   // the trade's SL when it closed
   long positionId = HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   ulong order = (ulong)HistoryDealGetInteger(deal, DEAL_ORDER);
   string comment = HistoryDealGetString(deal, DEAL_COMMENT);
   bool in = entry == DEAL_ENTRY_IN;
   bool buy = HistoryDealGetInteger(deal, DEAL_TYPE) == (in ? DEAL_TYPE_BUY : DEAL_TYPE_SELL);   // a sell deal closes a buy
   if(!in && entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY) return;
   if(!in && reason == DEAL_REASON_EXPERT) return;   // the EA's own close: recorded where it was made
   if(magic != InpMagic)   // the broker's close may not carry the magic: the trade's entry decides
   {
      long entryMagic;
      if(in || !AutoEntryMagic(positionId, entryMagic) || entryMagic != InpMagic) return;
   }
   if(!AutoClaim(AutoTicketName("D", deal))) return;   // the other chart recorded it

   long id = AutoTicketSignal((ulong)positionId, comment);
   if(in)
   {
      RecordAdd(id, "filled", (ulong)positionId, vol, price, "");
      bool limit = HistoryOrderSelect(order) && AutoPendingType((ENUM_ORDER_TYPE)HistoryOrderGetInteger(order, ORDER_TYPE));
      if(limit)   // a market fill was pushed when it was placed
      {
         AutoPush(StringFormat("%s: %s limit filled, %s @%s", AutoSignalLabel(id, (ulong)positionId), buy ? "BUY" : "SELL",
                               AutoLots(vol), Px(price)));
         AutoSetLast(StringFormat("signal %I64d %s: limit filled", id, buy ? "BUY" : "SELL"));
      }
      return;
   }

   double open = AutoOpenPrice(positionId);
   string side = open > 0 ? StringFormat("%s @%s", buy ? "BUY" : "SELL", Px(open)) : (buy ? "BUY" : "SELL");
   string label = id > 0 ? StringFormat("Signal %I64d %s", id, side) : side;
   string pips = open > 0 ? Pips((price - open) * (buy ? 1 : -1)) + " pips" : "";
   // Stopped at entry: the SL was at the entry, or the stop filled within $0.30 of it (slippage)
   bool atEntry = open > 0 && (MathAbs(price - open) <= 0.30 + 1e-9 || (dealSl > 0 && MathAbs(dealSl - open) < 2 * _Point));
   string what;
   if(reason == DEAL_REASON_TP)       what = "TP hit";
   else if(reason == DEAL_REASON_SO)  what = "stopped out by the broker (margin)";
   else if(reason == DEAL_REASON_SL)  what = atEntry ? "stopped at entry" : "SL hit";
   else                               what = "closed in MT5";
   RecordAdd(id, "closed", (ulong)positionId, vol, price, pips == "" ? what : what + ": " + pips);
   if(reason == DEAL_REASON_TP || reason == DEAL_REASON_SO || reason == DEAL_REASON_SL)
      AutoPush(label + ": " + what + (pips == "" || what == "stopped at entry" ? "" : " " + pips));
   AutoSetLast(StringFormat("signal %I64d: %s", id, what));
}
//+------------------------------------------------------------------+
