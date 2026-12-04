//+------------------------------------------------------------------+
//|                                     GoldGroupCopier/Status.mqh   |
//|  What the copier tells the Gold Signals app, in MT5's shared     |
//|  Common\Files\GoldSignals folder: its status (copier.txt,        |
//|  rewritten every 10 seconds) and what it did with each signal    |
//|  (copier_trades.csv, one line added each time).                  |
//+------------------------------------------------------------------+
// Uses from the main file: g_tester, UtcNow(), Stamp() and Px(); from Trade.mqh AutoSwitchOn(), AutoAlgoAllowed(),
// AutoWarn(), AutoLots(), AutoPendingCount(), AutoOpenCount() and AutoTicketGroup(); g_feedWrittenUtc, g_feedHead and
// g_feedGroupKey from Feed.mqh; GroupKey() from Groups.mqh; and AccountIsDemo() from Push.mqh.
//
// copier.txt has the zone EA's ea.txt format, so the app reads both the same way. ASCII, one key=value per line:
//   version=1
//   time_utc=2026-12-01 13:45:10
//   account=87654321
//   server=MetaQuotes-Demo
//   demo=1
//   symbol=XAUUSD
//   push=1                           TERMINAL_NOTIFICATIONS_ENABLED
//   mqid=1                           a MetaQuotes ID is set (TERMINAL_MQID)
//   algo=1                           MT5's Algo Trading button and the EA's "Allow Algo Trading" tick
//   auto=0                           the chart's Auto trade switch
//   last_signal_utc=2026-12-01 13:30 when the copier last did something (Trade.mqh's g_autoLastUtc), or empty
//   feed_utc=2026-12-01 13:45:08     the app's stamp in the last complete group_signals.csv read, or empty
//   waiting=1                        the copier's limits waiting
//   open=0                           the copier's trades open
//   app_choice=copier                the app's choice the copier last read (Choice.mqh's g_choiceUse), empty: no file
//   app_auto=1796290867 ok           the app's last Auto trade request this EA did (Trade.mqh's AutoAppRequest):
//                                    its id, then ok or why not; empty: none since the EA started
//   feed_group=772C642C              the key (Groups.mqh's GroupKey) of the group group_signals.csv holds, empty under
//                                    format 1 or before a file is read
//   setup_group=772C642C             the key of the group whose EA is in use, as the file says; empty: none, or format 1
//   setup=limit half                 that EA's entry and exits, as the file says; empty under format 1 (the inputs)
// It is written to copier.tmp, then moved over copier.txt, so the app never reads a half-written file. Not written in
// the Strategy Tester, nor before MT5 knows the account.
//
// copier_trades.csv: time_utc,id,account,state,ticket,lots,price,detail,group. group is the key of the signal's
// group: the group of the order or trade the line is about, else the group of the file read; empty under format 1.
// Lines from copier 1.00 have no group field. The states:
//   not_placed  not placed yet: detail says why (Auto trade off, spread, ...); tried again until the signal's hour is over
//   skipped     never placed: the price was past the SL, the signal can't be traded as written, or (the setup's market
//               entry) it wasn't placed within 5 minutes of the post
//   placed      a limit placed, or a trade opened at the market
//   filled      the trade opened
//   half        half closed and the SL moved to entry, or just the SL moved
//   closed      closed: TP, SL, at entry, 24 h after the signal, by the broker, or in MT5 by hand
//   expired     the limit wasn't filled within the hour
//   cancelled   the limit was deleted: the signal changed or was deleted, marked not taken, Auto trade turned off,
//               switched off in Gold Signals (another EA chosen), Gold Signals switched to another group or reads
//               another group than the EA in use, or deleted in MT5
// In the Strategy Tester the lines go to Common\Files\Tester_copier_trades.csv, emptied when a test starts.

#define STATUS_FOLDER        "GoldSignals"
#define STATUS_TMP           "GoldSignals\\copier.tmp"
#define STATUS_FILE          "GoldSignals\\copier.txt"
#define RECORDS_FILE         "GoldSignals\\copier_trades.csv"
#define RECORDS_TESTER_FILE  "Tester_copier_trades.csv"
#define RECORDS_HEADER       "time_utc,id,account,state,ticket,lots,price,detail,group"
#define STATUS_EVERY_MS      10000   // how often OnTimer rewrites the status
#define STATUS_NL            "\r\n"

ulong g_statusAt = 0;   // GetTickCount64() of the last try to write it (0 = not yet)

// Anything outside printable ASCII (a broker's name in another alphabet, a stray line break) becomes "?", so each
// value stays on its own line and the file stays ASCII.
string StatusAscii(string s)
{
   string out = s;
   int n = StringLen(out);
   for(int i = 0; i < n; i++)
   {
      ushort c = StringGetCharacter(out, i);
      if(c < 32 || c > 126) StringSetCharacter(out, i, '?');
   }
   return out;
}

string StatusBool(bool b) { return b ? "1" : "0"; }

// "2026-12-01 13:45:10"
string StatusStampSecs(datetime t)
{
   string s = TimeToString(t, TIME_DATE | TIME_SECONDS);
   StringReplace(s, ".", "-");
   return s;
}

// Prints at most once a minute, so a file the app holds open doesn't flood the Experts log every 10 seconds.
void StatusFail(string what, int err)
{
   AutoWarn("status", StringFormat("Couldn't %s for the Gold Signals app (error %d). Retrying every %d seconds.",
                                   what, err, STATUS_EVERY_MS / 1000));
}

// Writes Common\Files\GoldSignals\copier.txt now.
void StatusWrite()
{
   if(g_tester) return;
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   if(login == 0) return;   // MT5 isn't logged in yet: OnTimer tries again next second
   g_statusAt = GetTickCount64();

   // The groups and the setup the last file named (format 2); all empty under format 1 or before a file is read
   bool named = g_feedHead.format == 2;
   string setupGroup = named ? GroupKey(g_feedHead.setupGroup) : "";
   string setup = named && (g_feedHead.entry != "" || g_feedHead.exits != "") ? g_feedHead.entry + " " + g_feedHead.exits : "";

   string body =
      "version=1" + STATUS_NL +
      "time_utc=" + StatusStampSecs(UtcNow()) + STATUS_NL +
      "account=" + StringFormat("%I64d", login) + STATUS_NL +
      "server=" + StatusAscii(AccountInfoString(ACCOUNT_SERVER)) + STATUS_NL +
      "demo=" + StatusBool(AccountIsDemo()) + STATUS_NL +
      "symbol=" + StatusAscii(_Symbol) + STATUS_NL +
      "push=" + StatusBool(TerminalInfoInteger(TERMINAL_NOTIFICATIONS_ENABLED) != 0) + STATUS_NL +
      "mqid=" + StatusBool(TerminalInfoInteger(TERMINAL_MQID) != 0) + STATUS_NL +
      "algo=" + StatusBool(AutoAlgoAllowed()) + STATUS_NL +
      "auto=" + StatusBool(AutoSwitchOn()) + STATUS_NL +
      "last_signal_utc=" + (g_autoLastUtc > 0 ? Stamp(g_autoLastUtc) : "") + STATUS_NL +
      "feed_utc=" + (g_feedWrittenUtc > 0 ? StatusStampSecs(g_feedWrittenUtc) : "") + STATUS_NL +
      "waiting=" + (string)AutoPendingCount() + STATUS_NL +
      "open=" + (string)AutoOpenCount() + STATUS_NL +
      "app_choice=" + StatusAscii(g_choiceUse) + STATUS_NL +
      "app_auto=" + StatusAscii(g_autoAppResult) + STATUS_NL +
      "feed_group=" + g_feedGroupKey + STATUS_NL +
      "setup_group=" + setupGroup + STATUS_NL +
      "setup=" + StatusAscii(setup) + STATUS_NL;

   FolderCreate(STATUS_FOLDER, FILE_COMMON);   // already there after the first time; a real failure shows at FileOpen
   ResetLastError();
   int h = FileOpen(STATUS_TMP, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(h == INVALID_HANDLE) { StatusFail("open Common\\Files\\" + STATUS_TMP, GetLastError()); return; }
   uint written = FileWriteString(h, body);
   int err = GetLastError();
   FileClose(h);
   if(written == 0) { StatusFail("write Common\\Files\\" + STATUS_TMP, err); return; }   // copier.txt keeps the last good one

   ResetLastError();
   if(!FileMove(STATUS_TMP, FILE_COMMON, STATUS_FILE, FILE_COMMON | FILE_REWRITE))
      StatusFail("replace Common\\Files\\" + STATUS_FILE, GetLastError());
}

// Called by OnTimer every second: rewrites the file every 10 seconds.
void StatusTimer()
{
   if(g_statusAt != 0 && GetTickCount64() - g_statusAt < STATUS_EVERY_MS) return;
   StatusWrite();
}

// A detail for the CSV: ASCII, without commas (they'd split the line).
string RecordText(string s)
{
   string out = StatusAscii(s);
   StringReplace(out, ",", ";");
   return out;
}

// Adds a line to copier_trades.csv. The app may be reading it, or another chart writing: tried a few times. The line
// ends with the signal's group: the group of the order or trade it's about, else the group of the file read.
void RecordAdd(long id, string state, ulong ticket, double lots, double price, string detail)
{
   string name = g_tester ? RECORDS_TESTER_FILE : RECORDS_FILE;
   string group = AutoTicketGroup(ticket);   // "" without a ticket, or when its group isn't known
   if(group == "") group = g_feedGroupKey;
   string line = StringFormat("%s,%I64d,%I64d,%s,%s,%s,%s,%s,%s", StatusStampSecs(UtcNow()), id, AccountInfoInteger(ACCOUNT_LOGIN),
                              state, ticket > 0 ? StringFormat("%I64u", ticket) : "", lots > 0 ? AutoLots(lots) : "",
                              price > 0 ? Px(price) : "", RecordText(detail), group);
   if(!g_tester) FolderCreate(STATUS_FOLDER, FILE_COMMON);
   int h = INVALID_HANDLE, err = 0;
   for(int attempt = 0; attempt < 5 && h == INVALID_HANDLE; attempt++)
   {
      if(attempt > 0) Sleep(30);
      ResetLastError();
      h = FileOpen(name, FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ);
      err = GetLastError();
   }
   if(h == INVALID_HANDLE)
   {
      PrintFormat("Couldn't add to Common\\Files\\%s (error %d): %s", name, err, line);
      return;
   }
   bool empty = FileSize(h) == 0;
   FileSeek(h, 0, SEEK_END);
   if(empty) FileWriteString(h, RECORDS_HEADER + STATUS_NL);
   FileWriteString(h, line + STATUS_NL);
   FileClose(h);
}
//+------------------------------------------------------------------+
