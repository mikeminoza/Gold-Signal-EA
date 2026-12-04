//+------------------------------------------------------------------+
//|                                      GoldZoneSignals/Status.mqh |
//|  The status file the Gold Signals app reads for its guide:       |
//|  Common\Files\GoldSignals\ea.txt, rewritten every 10 seconds.    |
//|  The app's only word back is its choice (Choice.mqh).            |
//+------------------------------------------------------------------+
// Uses from the main file: g_tester, g_lastSignalUtc, UtcNow() and Stamp(); from Trade.mqh AutoSwitchOn(),
// AutoAlgoAllowed() and AutoWarn(); and AccountIsDemo() from Push.mqh.
//
// The format is fixed: the app parses it exactly. ASCII, one key=value per line, in this order:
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
//   last_signal_utc=2026-12-01 13:30 empty when there hasn't been a signal since the EA started
//   app_choice=zone                  the app's choice this EA last read (Choice.mqh's g_choiceUse), empty: no file
//   app_auto=1796290867 ok           the app's last Auto trade request this EA did (Trade.mqh's AutoAppRequest):
//                                    its id, then ok or why not; empty: none since the EA started
// It is written to ea.tmp, then moved over ea.txt, so the app never reads a half-written file. Not written in the
// Strategy Tester, nor before MT5 knows the account.

#define STATUS_FOLDER   "GoldSignals"
#define STATUS_TMP      "GoldSignals\\ea.tmp"
#define STATUS_FILE     "GoldSignals\\ea.txt"
#define STATUS_EVERY_MS 10000   // how often OnTimer rewrites it
#define STATUS_NL       "\r\n"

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

// Writes Common\Files\GoldSignals\ea.txt now.
void StatusWrite()
{
   if(g_tester) return;
   long login = AccountInfoInteger(ACCOUNT_LOGIN);
   if(login == 0) return;   // MT5 isn't logged in yet: OnTimer tries again next second
   g_statusAt = GetTickCount64();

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
      "last_signal_utc=" + (g_lastSignalUtc > 0 ? Stamp(g_lastSignalUtc) : "") + STATUS_NL +
      "app_choice=" + StatusAscii(g_choiceUse) + STATUS_NL +
      "app_auto=" + StatusAscii(g_autoAppResult) + STATUS_NL;

   FolderCreate(STATUS_FOLDER, FILE_COMMON);   // already there after the first time; a real failure shows at FileOpen
   ResetLastError();
   int h = FileOpen(STATUS_TMP, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(h == INVALID_HANDLE) { StatusFail("open Common\\Files\\" + STATUS_TMP, GetLastError()); return; }
   uint written = FileWriteString(h, body);
   int err = GetLastError();
   FileClose(h);
   if(written == 0) { StatusFail("write Common\\Files\\" + STATUS_TMP, err); return; }   // ea.txt keeps the last good one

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
//+------------------------------------------------------------------+
