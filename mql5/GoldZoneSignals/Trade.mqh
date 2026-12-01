//+------------------------------------------------------------------+
//|                                       GoldZoneSignals/Trade.mqh |
//|  Auto trade: when the chart's Auto trade switch is ON, the EA    |
//|  trades its own signals within the limits in the inputs. Every   |
//|  trade it opened is managed to the end, ON or OFF, and across    |
//|  restarts: half close and SL to entry at +$12, close at 17:00.   |
//+------------------------------------------------------------------+
// Uses from the main file: the "Auto trade" inputs, InpHalfAt, InpCloseAt, InpCloseUTC, g_tester, g_lastTrigger,
// UtcNow(), GmtOffset(), Px() and Pips(); and PushQueue(), AccountIsDemo() and AccountLabel() from Push.mqh.
//
// Its state lives in MT5's global variables (F3), shared by every chart in this terminal:
//   GZS_AUTO_<login>         1 = Auto trade ON for that account (missing or 0 = OFF)
//   GZS_LIVEOK_<login>       the live-account confirmation was accepted
//   GZS_T_<symbol>_<candle>  temporary: the lock one chart wins to trade the signal of that trigger candle
//   GZS_M_<ticket>           temporary: a chart is acting on that trade right now
//   GZS_H_<ticket>           the +$12 step: 1 half closed, 2 too small to split, 3 done
//   GZS_C_<ticket>           the 17:00 UTC close was pushed
//   GZS_A_<ticket>           temporary: "Algo Trading is off" was pushed for that trade
//   GZS_D_<deal>             temporary: the SL/TP push for that deal was sent

#define AUTO_OFF       "Auto trade is off"
#define AUTO_LOCK_SECS 120   // a trade lock older than this was left by a chart that stopped mid-step

// CTrade's PositionClosePartial works on hedging accounts only. On a netting account ClosePart sends the opposite
// deal tied to the position's ticket, so it can only shrink that position, never open a reverse one.
class CGzsTrade : public CTrade
{
public:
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

CGzsTrade g_trade;
string    g_autoLast = "";   // the last signal's outcome, for the panel
string    g_warnKey[];       // AutoWarn: what was printed and when, so retries print once a minute
datetime  g_warnAt[];

//+------------------------------------------------------------------+
//| Small helpers                                                    |
//+------------------------------------------------------------------+
string AutoName(string what, long login)        { return StringFormat("GZS_%s_%I64d", what, login); }
string AutoTicketName(string what, ulong ticket) { return StringFormat("GZS_%s_%I64u", what, ticket); }
string AutoTag(long sigId)                       { return StringFormat("GZS %I64d", sigId); }

bool AutoHedging() { return AccountInfoInteger(ACCOUNT_MARGIN_MODE) == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING; }

// Check 2: MT5's Algo Trading button and the EA's own "Allow Algo Trading" tick.
bool AutoAlgoAllowed() { return TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && MQLInfoInteger(MQL_TRADE_ALLOWED); }

bool AutoDone(uint rc) { return rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_DONE_PARTIAL || rc == TRADE_RETCODE_PLACED; }

string AutoFail() { return StringFormat("%s (%u)", g_trade.ResultRetcodeDescription(), g_trade.ResultRetcode()); }

void AutoTradeSetup()
{
   g_trade.SetExpertMagicNumber((ulong)InpMagic);
   g_trade.SetDeviationInPoints((ulong)MathMax(InpSlippage, 0));
   g_trade.SetTypeFillingBySymbol(_Symbol);
   g_trade.SetMarginMode();
   g_trade.LogLevel(LOG_LEVEL_NO);   // this file prints what happened; retries every second would flood the log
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

// The lock a chart holds while it acts on one trade, so two charts never close half of it twice. Holds the time it
// was taken; one older than AUTO_LOCK_SECS was left by a chart that stopped mid-step, and is taken over.
bool AutoLockTrade(string name)
{
   double now = (double)TimeLocal();
   if(!GlobalVariableCheck(name)) GlobalVariableTemp(name);
   if(GlobalVariableSetOnCondition(name, now, 0)) return true;
   double held = GlobalVariableGet(name);
   return held > 0 && now - held > AUTO_LOCK_SECS && GlobalVariableSetOnCondition(name, now, held);
}

void AutoUnlockTrade(string name) { GlobalVariableSet(name, 0); }

//+------------------------------------------------------------------+
//| The switch                                                       |
//+------------------------------------------------------------------+
// ON only when GZS_AUTO_<login> is 1 and, on a live account, its confirmation was accepted. Never in the tester.
bool AutoIsOn()
{
   if(g_tester) return false;
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   if(login == 0) return false;
   string key = AutoName("AUTO", login);
   if(!GlobalVariableCheck(key) || GlobalVariableGet(key) < 0.5) return false;
   return AccountIsDemo() || GlobalVariableCheck(AutoName("LIVEOK", login));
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
bool AutoSetOn(bool on, string &why)
{
   why = "";
   if(g_tester) { why = "Auto trade doesn't run in the Strategy Tester"; return false; }
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   if(login == 0) { why = "MT5 isn't logged into an account yet"; return false; }

   if(!on)
   {
      AutoSetFlag(AutoName("AUTO", login), 0);
      AutoDeletePending();
      PrintFormat("Auto trade OFF on %s: no new trades; trades already open are still managed", AccountLabel());
      return true;
   }

   if(!AutoInputsOk(why)) return false;
   if(!AccountIsDemo() && !GlobalVariableCheck(AutoName("LIVEOK", login)))
   {
      string ask = StringFormat("Turn on Auto trade for the LIVE account %I64d (%s)? The EA will place real trades with real money.",
                                login, AccountInfoString(ACCOUNT_SERVER));
      if(MessageBox(ask, "GoldZoneSignals", MB_YESNO | MB_ICONWARNING) != IDYES) { why = "not confirmed"; return false; }
      if(AccountInfoInteger(ACCOUNT_LOGIN) != login) { why = "the account changed while asking: try again"; return false; }
      AutoSetFlag(AutoName("LIVEOK", login), 1);
   }
   AutoSetFlag(AutoName("AUTO", login), 1);
   PrintFormat("Auto trade ON on %s", AccountLabel());
   return true;
}

// Deletes the EA's pending orders on this symbol. Its entries are at the market, so there are normally none.
void AutoDeletePending()
{
   AutoTradeSetup();
   for(int i = OrdersTotal() - 1; i >= 0; i--)
   {
      ulong ticket = OrderGetTicket(i);
      if(ticket == 0 || OrderGetInteger(ORDER_MAGIC) != InpMagic || OrderGetString(ORDER_SYMBOL) != _Symbol) continue;
      ENUM_ORDER_TYPE type = (ENUM_ORDER_TYPE)OrderGetInteger(ORDER_TYPE);
      if(type == ORDER_TYPE_BUY || type == ORDER_TYPE_SELL || type == ORDER_TYPE_CLOSE_BY) continue;   // not pending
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

// The EA's entries today, and its realised P/L today: profit, swap, commission and fees of its deals (an entry's
// commission is money already spent, so it counts too). False when the history can't be read.
bool AutoToday(int &trades, double &pnl)
{
   trades = 0;
   pnl = 0;
   if(!HistorySelect(AutoDayStart(), TimeCurrent() + 86400)) return false;
   int n = HistoryDealsTotal();
   for(int i = 0; i < n; i++)
   {
      ulong d = HistoryDealGetTicket(i);
      if(d == 0 || HistoryDealGetInteger(d, DEAL_MAGIC) != InpMagic) continue;
      if(HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_IN) trades++;
      pnl += HistoryDealGetDouble(d, DEAL_PROFIT) + HistoryDealGetDouble(d, DEAL_SWAP) +
             HistoryDealGetDouble(d, DEAL_COMMISSION) + HistoryDealGetDouble(d, DEAL_FEE);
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

bool AutoSignalFree(long sigId, string &why)
{
   int found = AutoFindTrade(sigId);
   if(found == 0) return true;
   why = found > 0 ? "this signal is already traded" : "couldn't read the trade history";
   return false;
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

bool AutoTry(int dir, double entry, double sl, long sigId, string &why)
{
   // 1. Auto is on (with usable inputs)
   if(!AutoIsOn()) { why = AUTO_OFF; return false; }
   if(!AutoInputsOk(why)) return false;
   // 2. Algo trading is allowed
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)) { why = "Algo Trading is off in MT5 (the toolbar button)"; return false; }
   if(!MQLInfoInteger(MQL_TRADE_ALLOWED)) { why = "\"Allow Algo Trading\" is off in the EA's settings"; return false; }
   // 3. Not traded yet
   if(!AutoSignalFree(sigId, why)) return false;
   // 4. The spread
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t) || t.bid <= 0 || t.ask <= 0) { why = "no price from the broker"; return false; }
   double spread = t.ask - t.bid;
   if(spread > InpMaxSpread + 1e-9) { why = StringFormat("spread $%.2f > $%.2f", spread, InpMaxSpread); return false; }
   // 5. Trades open. On a netting account any position on the symbol would merge with the new trade.
   bool netting = !AutoHedging();
   int open = 0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      if(PositionGetTicket(i) == 0) continue;
      if(netting && PositionGetString(POSITION_SYMBOL) == _Symbol)
      {
         why = StringFormat("a trade is already open on %s (netting account)", _Symbol);
         return false;
      }
      if(PositionGetInteger(POSITION_MAGIC) == InpMagic) open++;
   }
   int most = netting ? 1 : InpMaxTrades;
   if(open >= most) { why = StringFormat("%d EA trade%s open already (most %d)", open, open == 1 ? "" : "s", most); return false; }
   // 6. Trades today, 7. the daily stop
   int trades;
   double pnl;
   if(!AutoToday(trades, pnl)) { why = "couldn't read today's trade history"; return false; }
   if(trades >= InpMaxTradesDay) { why = StringFormat("%d EA trades today already (most %d)", trades, InpMaxTradesDay); return false; }
   double stop = InpDailyStopPct / 100.0 * AccountInfoDouble(ACCOUNT_BALANCE);
   if(pnl <= -stop)
   {
      why = StringFormat("daily stop: today's P/L is %s, the stop is %s (%s%% of the balance)", AutoMoney(pnl), AutoMoney(-stop),
                         AutoNum(InpDailyStopPct));
      return false;
   }
   // 8. The lot
   if(dir > 0 ? sl >= t.bid : sl <= t.ask) { why = "the price is already past the SL"; return false; }
   double lots = AutoLot(dir, dir > 0 ? t.ask : t.bid, sl, why);
   if(lots <= 0) return false;
   // 9. The lock: one chart per signal, then the trade check again right before sending
   string lock = StringFormat("GZS_T_%s_%I64d", StringSubstr(_Symbol, 0, 32), (long)g_lastTrigger);
   if(!AutoClaim(lock)) { why = "another chart is trading this signal"; return false; }
   if(!AutoSignalFree(sigId, why)) return false;

   AutoTradeSetup();
   double slPx = AutoNormPrice(sl);
   double tpPx = InpCloseAt > 0 ? AutoNormPrice(entry + dir * InpCloseAt) : 0;
   string tag = AutoTag(sigId);
   bool sent = dir > 0 ? g_trade.Buy(lots, _Symbol, 0, slPx, tpPx, tag) : g_trade.Sell(lots, _Symbol, 0, slPx, tpPx, tag);
   if(!sent || !AutoDone(g_trade.ResultRetcode()))
   {
      // A reply lost on the way (a timeout) can hide an order that went through: then it's traded, and managed.
      if(AutoFindTrade(sigId) != 1) { why = "the order failed: " + AutoFail(); return false; }
      PrintFormat("Auto trade: the order reported %s, but its trade is open", AutoFail());
   }

   double fill = g_trade.ResultPrice() > 0 ? g_trade.ResultPrice() : (dir > 0 ? t.ask : t.bid);
   double vol = g_trade.ResultVolume() > 0 ? g_trade.ResultVolume() : lots;
   ulong order = g_trade.ResultOrder();
   AutoPush(StringFormat("Opened %s %s @%s SL %s TP %s (%s)", dir > 0 ? "BUY" : "SELL", AutoLots(vol), Px(fill), Px(slPx),
                         tpPx > 0 ? Px(tpPx) : "none", tag));
   g_autoLast = order > 0 ? StringFormat("traded #%I64u", order) : "traded";
   return true;
}

// Trades a signal when Auto trade is ON and every check passes. True when a trade opened; otherwise `why` says why
// in one short sentence (AUTO_OFF when the switch is off).
bool AutoTrySignal(int dir, double entry, double sl, long sigId, string &why)
{
   why = "";
   if(AutoTry(dir, entry, sl, sigId, why)) return true;
   g_autoLast = why == AUTO_OFF ? "" : "not traded: " + why;
   if(why != AUTO_OFF) Print("Auto trade: not traded: ", why);
   return false;
}

//+------------------------------------------------------------------+
//| Managing the EA's trades                                         |
//+------------------------------------------------------------------+
// The +$12 step's flag: 0 not started, 1 half closed, 2 too small to split, 3 done.
int AutoHalfFlag(ulong ticket)
{
   string key = AutoTicketName("H", ticket);
   if(!GlobalVariableCheck(key)) return 0;
   int h = (int)MathRound(GlobalVariableGet(key));
   return h == 2 || h == 3 ? h : 1;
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

// Whether the EA already closed part of this (still open) position, from the position's own deals: 1 yes, 0 no,
// -1 unknown. Only the EA's own closes count (its magic, reason "expert"), not a part closed by hand.
int AutoPartClosed(long positionId)
{
   if(!HistorySelectByPosition(positionId)) return -1;
   int n = HistoryDealsTotal();
   for(int i = 0; i < n; i++)
   {
      ulong d = HistoryDealGetTicket(i);
      if(d == 0) continue;
      long entry = HistoryDealGetInteger(d, DEAL_ENTRY);
      if((entry == DEAL_ENTRY_OUT || entry == DEAL_ENTRY_OUT_BY) && HistoryDealGetInteger(d, DEAL_MAGIC) == InpMagic &&
         HistoryDealGetInteger(d, DEAL_REASON) == DEAL_REASON_EXPERT)
         return 1;
   }
   return 0;
}

ulong g_checkedTickets[];   // trades whose deals were checked this session (AutoRecover)

// Once per trade per session, for the selected position: if MT5 stopped while the half close was on its way, the
// half is closed but GZS_H_<ticket> wasn't saved. Its deals show it, so the step resumes at the SL move instead of
// waiting for +$12 again.
void AutoRecover(ulong ticket)
{
   int n = ArraySize(g_checkedTickets);
   for(int i = 0; i < n; i++)
      if(g_checkedTickets[i] == ticket) return;
   ArrayResize(g_checkedTickets, n + 1);
   g_checkedTickets[n] = ticket;
   if(InpHalfAt <= 0 || AutoHalfFlag(ticket) != 0) return;
   if(AutoPartClosed(PositionGetInteger(POSITION_IDENTIFIER)) != 1) return;
   AutoSetFlag(AutoTicketName("H", ticket), 1);
   PrintFormat("Auto trade: #%I64u had half closed before MT5 stopped: moving its SL to entry next", ticket);
}

// What the selected position needs now: 2 the 17:00 close, 1 the +$12 step, 0 nothing.
int AutoDue(ulong ticket)
{
   datetime closeAt = AutoCloseTime((datetime)PositionGetInteger(POSITION_TIME));
   if(closeAt > 0 && UtcNow() >= closeAt) return 2;
   if(InpHalfAt <= 0) return 0;
   int h = AutoHalfFlag(ticket);
   if(h == 3) return 0;
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   if(MathAbs(PositionGetDouble(POSITION_SL) - open) < 2 * _Point) return 0;   // the SL is at entry
   if(h > 0) return 1;                                                         // started before: finish it
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t)) return 0;
   bool buy = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
   double gain = buy ? t.bid - open : open - t.ask;
   return gain >= InpHalfAt ? 1 : 0;
}

// "BUY @4180.60: ", naming the selected position in its pushes
string AutoHead()
{
   bool buy = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
   return StringFormat("%s @%s: ", buy ? "BUY" : "SELL", Px(PositionGetDouble(POSITION_PRICE_OPEN)));
}

// Closes the selected position at the set hour. On failure (the market is closed, say) the next call, at most a
// second later, tries again; the push goes once, when it's closed.
void AutoCloseAtTime(ulong ticket, string head)
{
   bool buy = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   AutoTradeSetup();
   if(!g_trade.PositionClose(ticket) || !AutoDone(g_trade.ResultRetcode()))
   {
      AutoWarn("close " + (string)ticket, StringFormat("Auto trade: couldn't close #%I64u at %02d:00 UTC: %s. Trying again every second.",
                                                     ticket, InpCloseUTC, AutoFail()));
      return;
   }
   string sent = AutoTicketName("C", ticket);
   if(GlobalVariableCheck(sent)) return;   // pushed already (an earlier part of the close)
   AutoSetFlag(sent, 1);
   double px = g_trade.ResultPrice() > 0 ? g_trade.ResultPrice() : SymbolInfoDouble(_Symbol, buy ? SYMBOL_BID : SYMBOL_ASK);
   AutoPush(head + StringFormat("Closed at %02d:00 UTC: %s pips", InpCloseUTC, Pips((px - open) * (buy ? 1 : -1))));
}

// The +$12 step on the selected position: close half (when the volume splits into two lots of at least the minimum),
// then move the SL to entry. It works from the trade's own state (its SL, GZS_H_<ticket>, its deals), so after a
// restart or a refused request it finishes what's left, and never closes half twice.
void AutoHalfStep(ulong ticket, string head)
{
   string key = AutoTicketName("H", ticket);
   int h = AutoHalfFlag(ticket);
   bool buy = (ENUM_POSITION_TYPE)PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
   double open = PositionGetDouble(POSITION_PRICE_OPEN);
   double sl = PositionGetDouble(POSITION_SL);
   double tp = PositionGetDouble(POSITION_TP);
   double vol = PositionGetDouble(POSITION_VOLUME);
   long positionId = PositionGetInteger(POSITION_IDENTIFIER);
   AutoTradeSetup();

   if(h == 0)
   {
      double minLot = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
      double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
      int closed = AutoPartClosed(positionId);   // a half closed before the flag was saved (MT5 stopped)?
      if(closed < 0)
         AutoWarn("history " + (string)ticket, StringFormat("Auto trade: couldn't read #%I64u's deals: moving its SL to entry without closing half", ticket));
      if(closed == 0 && step > 0 && minLot > 0 && vol >= 2 * minLot - 1e-9)
      {
         double half = MathMax(MathFloor(vol / 2 / step + 1e-9) * step, minLot);
         half = NormalizeDouble(half, AutoVolDigits());
         if(!g_trade.ClosePart(ticket, half) || !AutoDone(g_trade.ResultRetcode()))
         {
            AutoWarn("half " + (string)ticket, StringFormat("Auto trade: couldn't close half of #%I64u: %s. Trying again.", ticket, AutoFail()));
            return;
         }
         h = 1;
      }
      else
         h = closed == 1 ? 1 : 2;
      AutoSetFlag(key, h);
   }

   // The SL is already past the entry (moved by hand): leave it.
   if(buy ? sl >= open - 2 * _Point : (sl > 0 && sl <= open + 2 * _Point))
   {
      AutoSetFlag(key, 3);
      if(h == 1) AutoPush(head + "Closed half (the SL was already past entry)");
      return;
   }

   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t)) return;
   double gain = buy ? t.bid - open : open - t.ask;
   if(gain <= 0)
   {
      // The price came back to the entry before the SL could move there (MT5 was closed, or the broker refused):
      // close what's left now, as the SL at entry would have.
      if(!g_trade.PositionClose(ticket) || !AutoDone(g_trade.ResultRetcode()))
      {
         AutoWarn("entry " + (string)ticket, StringFormat("Auto trade: couldn't close #%I64u at entry: %s. Trying again.", ticket, AutoFail()));
         return;
      }
      AutoSetFlag(key, 3);
      double px = g_trade.ResultPrice() > 0 ? g_trade.ResultPrice() : (buy ? t.bid : t.ask);
      AutoPush(head + StringFormat("%s at entry: %s pips (the SL couldn't be moved in time)",
                                   h == 1 ? "Closed half, then the rest" : "Closed", Pips((px - open) * (buy ? 1 : -1))));
      return;
   }

   if(!g_trade.PositionModify(ticket, AutoNormPrice(open), tp) || !AutoDone(g_trade.ResultRetcode()))
   {
      AutoWarn("sl " + (string)ticket, StringFormat("Auto trade: couldn't move #%I64u's SL to entry: %s. Trying again.", ticket, AutoFail()));
      return;
   }
   AutoSetFlag(key, 3);
   AutoPush(head + (h == 1 ? "Closed half, SL to entry" : "SL moved to entry"));
}

// Algo Trading is off while a trade needs the EA. When MT5's own button is off no chart can act, so the phone is
// told once (per trade, while MT5 runs); when only this chart's "Allow Algo Trading" is off, another chart may act,
// so it's only logged.
void AutoTellBlocked(ulong ticket, string head, int due)
{
   AutoWarn("algo " + (string)ticket, StringFormat("Auto trade: #%I64u needs %s, but Algo Trading is off", ticket,
                                                  due == 2 ? "closing" : "its SL moved to entry"));
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED) && AutoClaim(AutoTicketName("A", ticket)))
      AutoPush(head + StringFormat("can't %s: Algo Trading is off in MT5", due == 2 ? StringFormat("close at %02d:00 UTC", InpCloseUTC)
                                                                               : "move the SL to entry"));
}

void AutoManageOne(ulong ticket)
{
   if(!PositionSelectByTicket(ticket)) return;
   AutoRecover(ticket);
   if(AutoDue(ticket) == 0) return;
   string head = AutoHead();
   if(!AutoAlgoAllowed()) { AutoTellBlocked(ticket, head, AutoDue(ticket)); return; }
   if(!TerminalInfoInteger(TERMINAL_CONNECTED)) return;   // again when MT5 is back online

   string lock = AutoTicketName("M", ticket);
   if(!AutoLockTrade(lock)) return;   // another chart is acting on this trade right now
   // Read it again under the lock: another chart may have just acted on it.
   if(PositionSelectByTicket(ticket))
   {
      int due = AutoDue(ticket);
      if(due == 2)      AutoCloseAtTime(ticket, head);
      else if(due == 1) AutoHalfStep(ticket, head);
   }
   AutoUnlockTrade(lock);
}

// Every tick and every second: each of the EA's trades on this symbol, whether Auto trade is ON or OFF.
void AutoManage()
{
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

// The broker closed one of the EA's trades at its SL or TP: push it, once even with the EA on two charts.
void AutoOnTransaction(const MqlTradeTransaction &trans)
{
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0) return;
   ulong deal = trans.deal;
   if(!HistoryDealSelect(deal)) return;
   if(HistoryDealGetInteger(deal, DEAL_MAGIC) != InpMagic || HistoryDealGetString(deal, DEAL_SYMBOL) != _Symbol) return;
   long entry = HistoryDealGetInteger(deal, DEAL_ENTRY);
   if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY) return;
   long reason = HistoryDealGetInteger(deal, DEAL_REASON);
   if(reason != DEAL_REASON_SL && reason != DEAL_REASON_TP) return;

   double profit = HistoryDealGetDouble(deal, DEAL_PROFIT);
   double price = HistoryDealGetDouble(deal, DEAL_PRICE);
   long positionId = HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   bool buy = HistoryDealGetInteger(deal, DEAL_TYPE) == DEAL_TYPE_SELL;   // a sell deal closes a buy
   if(!AutoClaim(AutoTicketName("D", deal))) return;   // the other chart pushed it

   double open = AutoOpenPrice(positionId);
   string head = open > 0 ? StringFormat("%s @%s: ", buy ? "BUY" : "SELL", Px(open)) : (buy ? "BUY: " : "SELL: ");
   string pips = open > 0 ? " " + Pips((price - open) * (buy ? 1 : -1)) + " pips" : "";
   if(reason == DEAL_REASON_TP)       AutoPush(head + "TP hit" + pips);
   else if(MathAbs(profit) < 0.50)    AutoPush(head + "Stopped at entry");
   else                               AutoPush(head + "SL hit" + pips);
}
//+------------------------------------------------------------------+
