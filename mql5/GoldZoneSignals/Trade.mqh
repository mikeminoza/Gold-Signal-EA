//+------------------------------------------------------------------+
//|                                       GoldZoneSignals/Trade.mqh |
//|  Auto trade: when the chart's Auto trade switch is ON, the EA    |
//|  trades its own signals within the limits in the inputs. Every   |
//|  trade it opened is managed to the end, ON or OFF, and across    |
//|  restarts: half close and SL to entry at +$12, close at 17:00.   |
//+------------------------------------------------------------------+
// Uses from the main file: the "Auto trade" inputs, InpHalfAt, InpCloseAt, InpCloseUTC, g_tester, g_lastTrigger,
// UtcNow(), GmtOffset(), Px() and Pips(); ChoiceRead(), ChoiceAllows(), ChoiceKnown() and ChoiceWhy() from Choice.mqh; and
// PushQueue(), AccountIsDemo() and AccountLabel() from Push.mqh.
//
// Its state lives in MT5's global variables (F3), shared by every chart in this terminal. <acct> is the login and a
// short hash of the server, so the same login at another broker never shares them:
//   GZS_AUTO_<acct>           1 = Auto trade ON for that account (missing or 0 = OFF)
//   GZS_LIVEOK_<acct>         the live-account confirmation was accepted
//   GZS_T_<symbol>_<candle>   temporary: the lock one chart wins to trade the signal of that trigger candle
//   GZS_M_<acct>_<ticket>     temporary: a chart is acting on that trade right now (holds when it took the lock)
//   GZS_H_<acct>_<ticket>     the +$12 step: 4 reached, 1 half closed, 2 not split, 3 done
//   GZS_C_<acct>_<ticket>     the 17:00 UTC close was pushed
//   GZS_F_<acct>_<ticket>     temporary: "can't close at 17:00 UTC" was pushed
//   GZS_A_<acct>_<ticket>     temporary: "can't manage: Algo Trading is off" was pushed
//   GZS_D_<acct>_<deal>       temporary: the SL/TP/stop-out push for that deal was sent

#define AUTO_OFF        "Auto trade is off"
#define AUTO_LOCK_SECS  600   // a trade lock older than this was left by a chart that stopped mid-step
#define AUTO_BACKOFF    60    // seconds to wait after the server refuses for a reason that takes time to clear
#define AUTO_HALF_TRIES 5     // failed half closes before the step moves the SL without it

#define AUTO_NOT     0        // AutoTry: not traded
#define AUTO_TRADED  1        //          traded here
#define AUTO_COVERED 2        //          already traded by the EA (another chart, or another copy of it)

// The +$12 step's states, in GZS_H_<acct>_<ticket>
#define HALF_NONE    0
#define HALF_CLOSED  1
#define HALF_NOSPLIT 2
#define HALF_DONE    3
#define HALF_REACHED 4

// CTrade's PositionClosePartial works on hedging accounts only. On a netting account ClosePart sends the opposite
// deal tied to the position's ticket, so it can only shrink that position, never open a reverse one.
class CGzsTrade : public CTrade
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
   datetime closeFailSince; // TimeLocal(): the 17:00 close has been failing since then
};

CGzsTrade      g_trade;
AutoTradeState g_autoTrades[];
string         g_autoLast = "";   // the last signal's outcome, for the panel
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

bool   AutoLoggedIn()   { return AccountInfoInteger(ACCOUNT_LOGIN) != 0 && AccountInfoString(ACCOUNT_SERVER) != ""; }
string AutoAccountKey() { return StringFormat("%I64d_%s", AccountInfoInteger(ACCOUNT_LOGIN), AutoServerHash()); }
// At most 4 + 6 + 1 + 20 + 1 + 8 = 40 characters
string AutoName(string what) { return "GZS_" + what + "_" + AutoAccountKey(); }
// At most 4 + 1 + 1 + 29 + 1 + 20 = 56 characters, under MT5's 63
string AutoTicketName(string what, ulong ticket) { return StringFormat("GZS_%s_%s_%I64u", what, AutoAccountKey(), ticket); }
string AutoTag(long sigId) { return StringFormat("GZS %I64d", sigId); }

bool AutoHedging() { return AccountInfoInteger(ACCOUNT_MARGIN_MODE) == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING; }

// Check 2: MT5's Algo Trading button and the EA's own "Allow Algo Trading" tick.
bool AutoAlgoAllowed() { return TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && MQLInfoInteger(MQL_TRADE_ALLOWED); }

bool AutoDone(uint rc) { return rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_DONE_PARTIAL || rc == TRADE_RETCODE_PLACED; }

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

// The lock a chart holds while it acts on one trade, so two charts never close half of it twice. It holds a stamp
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
// The chart's button: ON when GZS_AUTO_<acct> is 1 and, on a live account, its confirmation was accepted. Never in
// the tester.
bool AutoSwitchOn()
{
   if(g_tester || !AutoLoggedIn()) return false;
   string key = AutoName("AUTO");
   if(!GlobalVariableCheck(key) || GlobalVariableGet(key) < 0.5) return false;
   return AccountIsDemo() || GlobalVariableCheck(AutoName("LIVEOK"));
}

// Auto trade: the button is ON and the Gold Signals app lets this EA trade (Choice.mqh). The tester ignores the app.
bool AutoIsOn() { return AutoSwitchOn() && (g_tester || ChoiceAllows()); }

// First in OnTimer, live only: reads the app's choice. While the button is ON but the app has chosen another EA (or
// none), this EA's pending orders are deleted (its entries are at the market, so there are normally none); its open
// trades are still managed to the end.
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
   AutoDeletePending();   // a refused delete is tried again next second
}

// The Gold Signals app's own Auto trade switch (the auto lines of ea_choice.txt, Choice.mqh). A request is done once:
// its id, the second it was asked, is kept in GZS_APPID. One older than AUTO_APP_FRESH seconds is left alone, so a request
// still in the file when the EA starts another day does nothing. It must name this EA and the account MT5 is logged
// into. The answer goes to the status file at once: "<id> ok", or "<id> <why not>".
#define AUTO_APP_FRESH 120

string g_autoAppResult = "";

void AutoAppRequest()
{
   if(g_choiceAutoId <= 0 || g_choiceAutoEa != CHOICE_ME) return;
   if(g_choiceAuto != "on" && g_choiceAuto != "off") return;
   if(!AutoLoggedIn()) return;   // tried again next second, while the request is new
   string key = "GZS_APPID";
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
   else if(InpRiskPct <= 0)         why = "the risk per trade must be above 0%";
   else if(InpMaxLot <= 0)          why = "the max lot must be above 0";
   else if(InpMinLotCeilPct < 0)    why = "the minimum-lot ceiling can't be below 0%";
   else if(InpMaxSpread <= 0)       why = "the max spread must be above $0";
   else if(InpMaxTrades < 1)        why = "the trades open must be at least 1";
   else if(InpMaxTradesDay < 1)     why = "the trades a day must be at least 1";
   else if(InpDailyStopPct <= 0)    why = "the daily stop must be above 0%";
   else if(InpSlippage < 0)         why = "the slippage can't be below 0";
   else return true;
   why = "check the Auto trade inputs: " + why;
   return false;
}

// Turns Auto trade ON or OFF for the account MT5 is logged into. ON asks once on a live account; OFF deletes the
// EA's pending orders and leaves its open trades to be managed to the end.
// fromApp: asked with the Gold Signals app's switch, where a live account was confirmed, so nothing is asked here.
bool AutoSetOn(bool on, string &why, bool fromApp = false)
{
   why = "";
   if(g_tester) { why = "Auto trade doesn't run in the Strategy Tester"; return false; }
   if(!AutoLoggedIn()) { why = "MT5 isn't logged into an account yet"; return false; }
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   string account = AutoAccountKey();

   if(!on)
   {
      AutoSetFlag(AutoName("AUTO"), 0);
      AutoDeletePending();
      PrintFormat("Auto trade OFF on %s%s: no new trades; trades already open are still managed", AccountLabel(),
                  fromApp ? " (from Gold Signals)" : "");
      return true;
   }

   if(!AutoInputsOk(why)) return false;
   if(!AccountIsDemo() && !GlobalVariableCheck(AutoName("LIVEOK")))
   {
      string ask = StringFormat("Turn on Auto trade for the LIVE account %I64d (%s)? The EA will place real trades with real money.",
                                login, AccountInfoString(ACCOUNT_SERVER));
      if(!fromApp && MessageBox(ask, "GoldZoneSignals", MB_YESNO | MB_ICONWARNING) != IDYES) { why = "not confirmed"; return false; }
      if(AutoAccountKey() != account) { why = "the account changed while asking: try again"; return false; }
      AutoSetFlag(AutoName("LIVEOK"), 1);
   }
   AutoSetFlag(AutoName("AUTO"), 1);
   PrintFormat("Auto trade ON on %s%s", AccountLabel(), fromApp ? " (from Gold Signals)" : "");
   return true;
}

// Deletes the EA's pending orders on this symbol. Its entries are at the market, so there are normally none.
void AutoDeletePending()
{
   if(InpMagic <= 0) return;   // never touch orders placed by hand
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket == 0 || OrderGetInteger(ORDER_MAGIC) != InpMagic || OrderGetString(ORDER_SYMBOL) != _Symbol) continue;
      ENUM_ORDER_TYPE type = (ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
      if(type == ORDER_TYPE_BUY || type == ORDER_TYPE_SELL || type == ORDER_TYPE_CLOSE_BY) continue;   // not pending
      AutoTradeSetup();
      if(g_trade.OrderDelete(ticket) && AutoDone(g_trade.ResultRetcode()))
         PrintFormat("Auto trade: deleted pending order #%I64u", ticket);
      else
         PrintFormat("Auto trade: couldn't delete pending order #%I64u: %s", ticket, AutoFail());
   }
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

int AutoTradesToday()
{
   int trades;
   double pnl;
   AutoToday(trades, pnl);
   return trades;
}

double AutoPnlToday()
{
   int trades;
   double pnl;
   AutoToday(trades, pnl);
   return pnl;
}

// True once today's P/L reaches the daily stop (InpDailyStopPct of the balance).
bool AutoDailyStopHit()
{
   int trades;
   double pnl;
   if(!AutoToday(trades, pnl)) return false;
   return pnl <= -InpDailyStopPct / 100.0 * AccountInfoDouble(ACCOUNT_BALANCE);
}

string AutoLastResult() { return g_autoLast; }

//+------------------------------------------------------------------+
//| Opening a trade for a signal                                     |
//+------------------------------------------------------------------+
// 1 when this signal already has a trade, 0 when it hasn't, -1 when the history can't be read. A trade is a
// position, order or today's deal whose comment is "GZS <sigId>", or an EA entry on this symbol since the signal's
// trigger candle opened: another chart's copy of the same signal can be stamped a second apart, or the broker may
// rewrite comments.
int AutoFindTrade(long sigId)
{
   string tag = AutoTag(sigId);
   datetime since = g_lastTrigger;

   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) == 0) continue;
      if(StringFind(PositionGetString(POSITION_COMMENT), tag) == 0) return 1;
      if(PositionGetInteger(POSITION_MAGIC) == InpMagic && PositionGetString(POSITION_SYMBOL) == _Symbol &&
         (datetime)PositionGetInteger(POSITION_TIME) >= since) return 1;
   }
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      if(OrderGetTicket(i) == 0) continue;
      if(StringFind(OrderGetString(ORDER_COMMENT), tag) == 0) return 1;
      if(OrderGetInteger(ORDER_MAGIC) == InpMagic && OrderGetString(ORDER_SYMBOL) == _Symbol &&
         (datetime)OrderGetInteger(ORDER_TIME_SETUP) >= since) return 1;
   }
   datetime from = AutoDayStart();
   if(since < from) from = since;
   if(!HistorySelect(from, TimeCurrent() + 86400)) return -1;
   int n = HistoryDealsTotal();
   for(int i = 0; i < n; i++)
   {
      ulong d = HistoryDealGetTicket(i);
      if(d == 0) continue;
      if(StringFind(HistoryDealGetString(d, DEAL_COMMENT), tag) == 0) return 1;
      if(HistoryDealGetInteger(d, DEAL_MAGIC) == InpMagic && HistoryDealGetString(d, DEAL_SYMBOL) == _Symbol &&
         HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_IN && (datetime)HistoryDealGetInteger(d, DEAL_TIME) >= since)
         return 1;
   }
   return 0;
}

// The lot for a signal: InpRiskPct of the balance lost at the SL, worked out with the symbol's own profit maths
// (OrderCalcProfit), so a contract that isn't 100 oz, or an account not in USD, is handled. 0 with `why` when the
// trade must be skipped.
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

int AutoTry(int dir, double entry, double sl, long sigId, string &why, string &opened)
{
   // 1. Auto is on (and this EA is the one chosen in the app), with usable inputs
   if(!AutoIsOn()) { why = AutoSwitchOn() ? ChoiceWhy() : AUTO_OFF; return AUTO_NOT; }
   if(!AutoInputsOk(why)) return AUTO_NOT;
   // 2. Algo trading is allowed
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)) { why = "Algo Trading is off in MT5 (the toolbar button)"; return AUTO_NOT; }
   if(!MQLInfoInteger(MQL_TRADE_ALLOWED)) { why = "\"Allow Algo Trading\" is off in the EA's settings"; return AUTO_NOT; }
   // 3. Not traded yet
   int found = AutoFindTrade(sigId);
   if(found > 0) { why = "this signal is already traded by the EA"; return AUTO_COVERED; }
   if(found < 0) { why = "couldn't read the trade history"; return AUTO_NOT; }
   // 4. The spread
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t) || t.bid <= 0 || t.ask <= 0) { why = "no price from the broker"; return AUTO_NOT; }
   double spread = t.ask - t.bid;
   if(spread > InpMaxSpread + 1e-9) { why = StringFormat("spread $%.2f > $%.2f", spread, InpMaxSpread); return AUTO_NOT; }
   // 5. Trades open. On a netting account any position on the symbol would merge with the new trade.
   bool netting = !AutoHedging();
   int open = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) == 0) continue;
      if(netting && PositionGetString(POSITION_SYMBOL) == _Symbol)
      {
         why = StringFormat("a trade is already open on %s (netting account)", _Symbol);
         return AUTO_NOT;
      }
      if(PositionGetInteger(POSITION_MAGIC) == InpMagic) open++;
   }
   int most = netting ? 1 : InpMaxTrades;
   if(open >= most) { why = StringFormat("%d EA trade%s open already (most %d)", open, open == 1 ? "" : "s", most); return AUTO_NOT; }
   // 6. Trades today, 7. the daily stop
   int trades;
   double pnl;
   if(!AutoToday(trades, pnl)) { why = "couldn't read today's trade history"; return AUTO_NOT; }
   if(trades >= InpMaxTradesDay) { why = StringFormat("%d EA trades today already (most %d)", trades, InpMaxTradesDay); return AUTO_NOT; }
   double stop = InpDailyStopPct / 100.0 * AccountInfoDouble(ACCOUNT_BALANCE);
   if(pnl <= -stop)
   {
      why = StringFormat("daily stop: today's P/L is %s, the stop is %s (%s%% of the balance)", AutoMoney(pnl), AutoMoney(-stop),
                         AutoNum(InpDailyStopPct));
      return AUTO_NOT;
   }
   // 8. The lot
   if(dir > 0 ? sl >= t.bid : sl <= t.ask) { why = "the price is already past the SL"; return AUTO_NOT; }
   double lots = AutoLot(dir, dir > 0 ? t.ask : t.bid, sl, why);
   if(lots <= 0) return AUTO_NOT;
   // 9. The lock: one chart per signal, then the trade check again right before sending
   string lock = StringFormat("GZS_T_%s_%I64d", StringSubstr(_Symbol, 0, 32), (long)g_lastTrigger);
   if(!AutoClaim(lock)) { why = "another chart is trading this signal"; return AUTO_COVERED; }
   found = AutoFindTrade(sigId);
   if(found > 0) { why = "this signal is already traded by the EA"; return AUTO_COVERED; }
   if(found < 0) { why = "couldn't read the trade history"; return AUTO_NOT; }

   AutoTradeSetup();
   double slPx = AutoNormPrice(sl);
   double tpPx = InpCloseAt > 0 ? AutoNormPrice(entry + dir * InpCloseAt) : 0;
   string tag = AutoTag(sigId);
   bool sent = dir > 0 ? g_trade.Buy(lots, _Symbol, 0, slPx, tpPx, tag) : g_trade.Sell(lots, _Symbol, 0, slPx, tpPx, tag);
   if(!sent || !AutoDone(g_trade.ResultRetcode()))
   {
      // A reply lost on the way (a timeout) can hide an order that went through: then it's traded, and managed.
      if(AutoFindTrade(sigId) != 1) { why = "the order failed: " + AutoFail(); return AUTO_NOT; }
      PrintFormat("Auto trade: the order reported %s, but its trade is open", AutoFail());
   }

   double fill = g_trade.ResultPrice() > 0 ? g_trade.ResultPrice() : (dir > 0 ? t.ask : t.bid);
   double vol = g_trade.ResultVolume() > 0 ? g_trade.ResultVolume() : lots;
   ulong order = g_trade.ResultOrder();
   opened = StringFormat("Opened %s %s @%s SL %s TP %s (%s)", dir > 0 ? "BUY" : "SELL", AutoLots(vol), Px(fill), Px(slPx),
                         tpPx > 0 ? Px(tpPx) : "none", tag);
   g_autoLast = order > 0 ? StringFormat("traded #%I64u", order) : "traded";
   return AUTO_TRADED;
}

// Trades a signal when Auto trade is ON and every check passes. True when the signal has a trade: opened here
// (`opened` is its push, for the caller to queue after the signal's own push) or already by the EA on another chart
// (`opened` is empty; only logged, since that chart pushes it). False when it isn't traded: `why` says why in one
// short sentence (AUTO_OFF when the switch is off).
bool AutoTrySignal(int dir, double entry, double sl, long sigId, string &why, string &opened)
{
   why = "";
   opened = "";
   int r = AutoTry(dir, entry, sl, sigId, why, opened);
   if(r == AUTO_TRADED)
   {
      Print("Auto trade: ", opened);
      return true;
   }
   if(r == AUTO_COVERED)
   {
      g_autoLast = "traded by another chart";
      Print("Auto trade: not traded on this chart: ", why);
      return true;
   }
   g_autoLast = why == AUTO_OFF ? "" : "not traded: " + why;
   if(why != AUTO_OFF) Print("Auto trade: not traded: ", why);
   return false;
}

//+------------------------------------------------------------------+
//| Managing the EA's trades                                         |
//+------------------------------------------------------------------+
// The +$12 step's state (HALF_*). An unknown value counts as reached-but-not-split, which re-checks the volume.
int AutoHalfFlag(ulong ticket)
{
   string key = AutoTicketName("H", ticket);
   if(!GlobalVariableCheck(key)) return HALF_NONE;
   int h = (int)MathRound(GlobalVariableGet(key));
   return h >= HALF_CLOSED && h <= HALF_REACHED ? h : HALF_REACHED;
}

// The UTC time the trade is closed: the open's UTC day at InpCloseUTC, or the next day's if that isn't after the
// open. 0 = never.
datetime AutoCloseTime(datetime openServer)
{
   if(InpCloseUTC < 0) return 0;
   long openUtc = (long)openServer - GmtOffset();
   long at = openUtc - openUtc % 86400 + InpCloseUTC * 3600;
   if(at <= openUtc) at += 86400;
   return (datetime)at;
}

bool AutoSlAtEntry() { return MathAbs(PositionGetDouble(POSITION_SL) - PositionGetDouble(POSITION_PRICE_OPEN)) < 2 * _Point; }

// The selected position's gain now, in $ per oz: bid - open for a buy, open - ask for a sell. False with no price.
bool AutoGain(double &gain)
{
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t) || t.bid <= 0 || t.ask <= 0) return false;
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   gain = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY ? t.bid - open : open - t.ask;
   return true;
}

// Saves "+$12 reached" for a trade (flushed to disk), under the trade's lock so it never overwrites a later state
// another chart has just saved. False when another chart holds the lock (try again next call).
bool AutoSetReached(ulong ticket)
{
   string lock = AutoTicketName("M", ticket);
   double stamp;
   if(!AutoLockTrade(lock, stamp)) return false;
   if(AutoHalfFlag(ticket) == HALF_NONE) AutoSetFlag(AutoTicketName("H", ticket), HALF_REACHED);
   AutoUnlockTrade(lock, stamp);
   return true;
}

// The first touch of +$12 is remembered at once, before anything that could stop the step (Algo Trading off, no
// connection, MT5 closing), so the step still happens if the price falls back before it can.
void AutoTrigger(ulong ticket)
{
   if(InpHalfAt <= 0 || AutoHalfFlag(ticket) != HALF_NONE || AutoSlAtEntry()) return;
   double gain;
   if(AutoGain(gain) && gain >= InpHalfAt) AutoSetReached(ticket);
}

// Once per trade per session, for the selected position: if it's older than this chart's watch, the EA may have
// been off when it reached +$12. Its minute bars since the open tell; if so, the step is marked reached.
void AutoRecover(ulong ticket, int k)
{
   if(g_autoTrades[k].checked) return;
   if(InpHalfAt <= 0 || AutoHalfFlag(ticket) != HALF_NONE || AutoSlAtEntry()) { g_autoTrades[k].checked = true; return; }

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
      PrintFormat("Auto trade: no minute bars to check whether #%I64u reached +$%s while the EA was off", ticket, AutoNum(InpHalfAt));
      return;
   }

   bool buy = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   double best = -DBL_MAX;
   for(int i = 0; i < n; i++)   // bars are bid prices; a sell's gain is at the ask, so the bar's spread is added
      best = MathMax(best, buy ? r[i].high - open : open - (r[i].low + r[i].spread * _Point));
   if(best < InpHalfAt + 0.20) { g_autoTrades[k].checked = true; return; }   // a margin over bar noise
   if(!AutoSetReached(ticket)) return;   // another chart holds the lock: again next call
   g_autoTrades[k].checked = true;
   PrintFormat("Auto trade: #%I64u reached +$%s while the EA was off: finishing its +$%s step now", ticket,
               AutoNum(InpHalfAt), AutoNum(InpHalfAt));
}

// What the selected position needs now: 2 the 17:00 close, 1 the +$12 step, 0 nothing.
int AutoDue(ulong ticket)
{
   datetime closeAt = AutoCloseTime((datetime)PositionGetInteger(POSITION_TIME));
   if(closeAt > 0 && UtcNow() >= closeAt) return 2;
   if(InpHalfAt <= 0) return 0;
   int h = AutoHalfFlag(ticket);
   if(h == HALF_DONE || AutoSlAtEntry()) return 0;
   if(h != HALF_NONE) return 1;   // reached before: finish it, wherever the price is now
   double gain;
   return AutoGain(gain) && gain >= InpHalfAt ? 1 : 0;
}

// "BUY @4180.60", naming the selected position in its pushes
string AutoLabel()
{
   bool buy = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
   return StringFormat("%s @%s", buy ? "BUY" : "SELL", Px(PositionGetDouble(POSITION_PRICE_OPEN)));
}

// Closes the selected position at the set hour. `send` is false while the schedule says the market is closed (no
// request then); after a refusal that takes time to clear it waits AUTO_BACKOFF seconds; otherwise it tries again
// next call. One push when it has closed, and one when it can't: told at once for a closed market or a back-off
// refusal, after 30 s of failures otherwise, so a one-off requote that works a second later isn't pushed.
void AutoCloseAtTime(ulong ticket, int k, string label, bool send, bool sessionOpen)
{
   bool buy = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   string reason = "the market is closed";
   bool tell = !sessionOpen;
   if(send)
   {
      AutoTradeSetup();
      if(g_trade.PositionClose(ticket) && AutoDone(g_trade.ResultRetcode()))
      {
         g_autoTrades[k].closeFailSince = 0;
         string sent = AutoTicketName("C", ticket);
         if(GlobalVariableCheck(sent)) return;   // pushed already (an earlier part of the close)
         AutoSetFlag(sent, 1);
         double px = g_trade.ResultPrice() > 0 ? g_trade.ResultPrice() : SymbolInfoDouble(_Symbol, buy ? SYMBOL_BID : SYMBOL_ASK);
         AutoPush(label + StringFormat(": Closed at %02d:00 UTC: %s pips", InpCloseUTC, Pips((px - open) * (buy ? 1 : -1))));
         return;
      }
      reason = AutoReason();
      AutoBackoff(k);
      datetime now = TimeLocal();
      if(g_autoTrades[k].closeFailSince == 0) g_autoTrades[k].closeFailSince = now;
      tell = tell || AutoBackoffCode(g_trade.ResultRetcode()) || now - g_autoTrades[k].closeFailSince >= 30;
   }
   AutoWarn("close " + (string)ticket, StringFormat("Auto trade: couldn't close #%I64u at %02d:00 UTC (%s): trying again",
                                                  ticket, InpCloseUTC, reason));
   if(tell && AutoClaim(AutoTicketName("F", ticket)))
      AutoPush(label + StringFormat(": can't close at %02d:00 UTC (%s), retrying", InpCloseUTC, reason));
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

// The +$12 step on the selected position, once +$12 was reached: while it's in profit, close half (when the volume
// splits into two lots of at least the minimum, and it hasn't been closed already) and move the SL to entry; at or
// past the entry, close it all at the market, as the SL at entry would have. It works from the trade's own state
// (GZS_H_, its SL, its volume against its entry), so after a restart or a refusal it finishes what's left, and never
// closes half twice.
void AutoHalfStep(ulong ticket, int k, string label)
{
   string key = AutoTicketName("H", ticket);
   int h = AutoHalfFlag(ticket);
   bool buy = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   double sl = PositionGetDouble(POSITION_SL);
   double tp = PositionGetDouble(POSITION_TP);
   double vol = PositionGetDouble(POSITION_VOLUME);
   long positionId = PositionGetInteger(POSITION_IDENTIFIER);
   double gain;
   if(!AutoGain(gain)) return;
   if(h == HALF_NONE && gain < InpHalfAt) return;   // not reached after all (the price moved before the lock)

   if((h == HALF_NONE || h == HALF_REACHED) && gain > 0)
   {
      double minLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
      double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
      int reduced = AutoReduced(positionId, vol, step);
      if(reduced < 0)
         AutoWarn("history " + (string)ticket, StringFormat("Auto trade: couldn't read #%I64u's deals: moving its SL to entry without closing half", ticket));
      if(reduced == 0 && step > 0 && minLot > 0 && vol >= 2 * minLot - 1e-9)
      {
         double half = NormalizeDouble(MathMax(MathFloor(vol / 2 / step + 1e-9) * step, minLot), AutoVolDigits());
         AutoTradeSetup();
         if(g_trade.ClosePart(ticket, half) && AutoDone(g_trade.ResultRetcode()))
            h = HALF_CLOSED;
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
      // +$12 was reached, but the price is back at or past the entry before the SL could move there (MT5 was
      // closed, or the broker refused): close what's left now, as the SL at entry would have.
      if(!g_trade.PositionClose(ticket) || !AutoDone(g_trade.ResultRetcode()))
      {
         AutoBackoff(k);
         AutoWarn("entry " + (string)ticket, StringFormat("Auto trade: couldn't close #%I64u at entry: %s. Trying again.", ticket, AutoFail()));
         return;
      }
      AutoSetFlag(key, HALF_DONE);
      double px = g_trade.ResultPrice() > 0 ? g_trade.ResultPrice() : SymbolInfoDouble(_Symbol, buy ? SYMBOL_BID : SYMBOL_ASK);
      AutoPush(label + StringFormat(": %s at %s pips (the SL couldn't be moved to entry in time)",
                                    h == HALF_CLOSED ? "Closed half, then the rest" : "Closed", Pips((px - open) * (buy ? 1 : -1))));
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
   AutoPush(label + (h == HALF_CLOSED ? ": Closed half, SL to entry" : ": SL moved to entry"));
}

// Algo Trading is off while a trade needs the EA: push once (per trade, while MT5 runs). When only this chart's
// "Allow Algo Trading" is off another chart may manage it, so the push waits 30 s to see if the step gets done.
void AutoTellBlocked(ulong ticket, int k, string label)
{
   bool terminalOff = !TerminalInfoInteger(TERMINAL_TRADE_ALLOWED);
   string reason = terminalOff ? "Algo Trading is off in MT5" : "\"Allow Algo Trading\" is off in the EA's settings";
   AutoWarn("algo " + (string)ticket, StringFormat("Auto trade: can't manage #%I64u (%s): %s", ticket, label, reason));
   datetime now = TimeLocal();
   if(g_autoTrades[k].blockedSince == 0) g_autoTrades[k].blockedSince = now;
   if(!terminalOff && now - g_autoTrades[k].blockedSince < 30) return;
   if(AutoClaim(AutoTicketName("A", ticket)))
      AutoPush(StringFormat("Can't manage %s: %s", label, reason));
}

void AutoManageOne(ulong ticket)
{
   if(!PositionSelectByTicket(ticket)) return;
   int k = AutoState(ticket);
   AutoRecover(ticket, k);
   AutoTrigger(ticket);
   int due = AutoDue(ticket);
   if(due == 0) { g_autoTrades[k].blockedSince = 0; return; }

   string label = AutoLabel();
   if(!AutoAlgoAllowed()) { AutoTellBlocked(ticket, k, label); return; }
   g_autoTrades[k].blockedSince = 0;
   if(!TerminalInfoInteger(TERMINAL_CONNECTED)) return;      // again when MT5 is back online
   if(TimeLocal() < g_autoTrades[k].retryAt) return;          // backing off after a refusal
   // While the schedule says the market is closed, nothing is sent, except one request every 5 minutes in case the
   // schedule is wrong; a real "market closed" reply then backs off as usual.
   bool sessionOpen = AutoSessionOpen();
   bool send = sessionOpen || TimeLocal() >= g_autoTrades[k].scheduleTryAt;
   if(!send && due == 1)
   {
      AutoWarn("session " + (string)ticket, StringFormat("Auto trade: #%I64u's +$%s step waits for the market to open", ticket, AutoNum(InpHalfAt)));
      return;
   }

   string lock = AutoTicketName("M", ticket);
   double stamp;
   if(!AutoLockTrade(lock, stamp)) return;   // another chart is acting on this trade right now
   if(!sessionOpen && send) g_autoTrades[k].scheduleTryAt = TimeLocal() + 300;
   // Read it again under the lock: another chart may have just acted on it.
   if(PositionSelectByTicket(ticket))
   {
      due = AutoDue(ticket);
      if(due == 2)                AutoCloseAtTime(ticket, k, label, send, sessionOpen);
      else if(due == 1 && send)   AutoHalfStep(ticket, k, label);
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

// The broker closed one of the EA's trades at its SL or TP, or stopped it out: push it, once even with the EA on
// two charts.
void AutoOnTransaction(const MqlTradeTransaction &trans)
{
   if(InpMagic <= 0 || trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0) return;
   ulong deal = trans.deal;
   if(!HistoryDealSelect(deal) || HistoryDealGetString(deal, DEAL_SYMBOL) != _Symbol) return;
   long entry = HistoryDealGetInteger(deal, DEAL_ENTRY);
   if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY) return;
   long reason = HistoryDealGetInteger(deal, DEAL_REASON);
   if(reason != DEAL_REASON_SL && reason != DEAL_REASON_TP && reason != DEAL_REASON_SO) return;

   long magic = HistoryDealGetInteger(deal, DEAL_MAGIC);
   double price = HistoryDealGetDouble(deal, DEAL_PRICE);
   double dealSl = HistoryDealGetDouble(deal, DEAL_SL);   // the trade's SL when it closed
   long positionId = HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   bool buy = HistoryDealGetInteger(deal, DEAL_TYPE) == DEAL_TYPE_SELL;   // a sell deal closes a buy
   if(magic != InpMagic)   // the broker's close may not carry the magic: the trade's entry decides
   {
      long entryMagic;
      if(!AutoEntryMagic(positionId, entryMagic) || entryMagic != InpMagic) return;
   }
   if(!AutoClaim(AutoTicketName("D", deal))) return;   // the other chart pushed it

   double open = AutoOpenPrice(positionId);
   string label = open > 0 ? StringFormat("%s @%s", buy ? "BUY" : "SELL", Px(open)) : (buy ? "BUY" : "SELL");
   string pips = open > 0 ? " " + Pips((price - open) * (buy ? 1 : -1)) + " pips" : "";
   // Stopped at entry: the SL was at the entry, or the stop filled within $0.30 of it (slippage)
   bool atEntry = open > 0 && (MathAbs(price - open) <= 0.30 + 1e-9 || (dealSl > 0 && MathAbs(dealSl - open) < 2 * _Point));
   if(reason == DEAL_REASON_TP)       AutoPush(label + ": TP hit" + pips);
   else if(reason == DEAL_REASON_SO)  AutoPush(label + ": stopped out by the broker (margin)" + pips);
   else if(atEntry)                   AutoPush(label + ": Stopped at entry");
   else                               AutoPush(label + ": SL hit" + pips);
}
//+------------------------------------------------------------------+
