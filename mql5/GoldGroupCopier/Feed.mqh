//+------------------------------------------------------------------+
//|                                       GoldGroupCopier/Feed.mqh   |
//|  The group's signals, from the Gold Signals app: the file        |
//|  Common\Files\GoldSignals\group_signals.csv, which the app       |
//|  rewrites when its signals change, and every 30 seconds.         |
//+------------------------------------------------------------------+
// Uses g_tester from the main file; FeedHead, FeedHeadParse(), FeedTime() and GroupKey() from Groups.mqh.
//
// The format is fixed (the app's copier.py writes it). ASCII, one line each:
//   feed,2,2026-12-03 09:41:07,-1002681139854,-1002681139854,limit,half
//                                                             format 2, written by the app at this time (UTC), the
//                                                             group it reads, the group whose EA is in use and its
//                                                             setup (Groups.mqh). Format 1, "feed,1,<time>", from an
//                                                             app before the EA page, is still read.
//   id,rev,posted_utc,direction,entry_low,entry_high,sl,state the header
//   812,1a2b3c4d,2026-12-03 09:41:02,buy,4180.00,4185.00,4175.00,ok
//   end
// When the setup's exits are "group" (the group's own TPs), the header and each line end with two more fields:
//   id,rev,posted_utc,direction,entry_low,entry_high,sl,state,tp1,tp_last
//   812,5e6f7a8b,2026-12-03 09:41:02,buy,4180.00,4185.00,4175.00,ok,4190.00,4215.00
// their first and last TP (0.00 for a signal without one), and rev then changes with them too.
// id: the group's Telegram message. rev: 8 hex digits that change when the signal's direction, range or SL change.
// state: ok, deleted (the group deleted it, or it was re-read as not a signal), skip (the user clicked "I didn't take
// it" in the app) or app (the user placed it from the app: the copier must not place it too). Anything but ok is never
// placed, and its waiting limit is deleted. A file without its "end" line is still being written: it's read again
// next second.
// In the Strategy Tester the EA reads Tester_group_signals.csv instead (python -m goldsignals copier-feed --all).

#define FEED_FILE         "GoldSignals\\group_signals.csv"
#define FEED_TESTER_FILE  "Tester_group_signals.csv"

struct FeedSignal
{
   long     id;
   string   rev;
   double   revNum;     // rev as a number, for the global variables (which hold numbers only)
   datetime postedUtc;
   int      dir;        // +1 buy, -1 sell, 0 not readable
   double   lo, hi, sl;
   string   state;      // ok, deleted, skip, app
   double   tp1, tpLast; // the group's first and last TP, sent for the "group" exits; 0 when not sent or it has none
};

FeedSignal g_feed[];
FeedHead   g_feedHead;             // the last complete file's first line (format 0 until one is read)
string     g_feedGroupKey = "";    // GroupKey of the group it reads, which its signals' names carry ("" under format 1)
datetime   g_feedWrittenUtc = 0;   // when the app last wrote the file, by its own clock (0 = not read yet)
datetime   g_feedReadUtc = 0;      // when this EA last read a complete file, UTC
bool       g_feedMissing = true;   // the file isn't there (the app hasn't run on this PC, or never wrote it)

// "1a2b3c4d" as a number (0 to 4294967295, exact in a double)
double FeedRevNum(string rev)
{
   double v = 0;
   int n = StringLen(rev);
   for(int i = 0; i < n; i++)
   {
      ushort c = StringGetCharacter(rev, i);
      int d = c >= '0' && c <= '9' ? c - '0' : (c >= 'a' && c <= 'f' ? c - 'a' + 10 : (c >= 'A' && c <= 'F' ? c - 'A' + 10 : 0));
      v = v * 16 + d;
   }
   return v;
}

// Reads the file into g_feed, and its first line into g_feedHead. False, with both as they were, when the file is
// missing, still being written, or not format 1 or 2.
bool FeedRead()
{
   string name = g_tester ? FEED_TESTER_FILE : FEED_FILE;
   ResetLastError();
   int h = FileOpen(name, FILE_READ | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(h == INVALID_HANDLE)
   {
      g_feedMissing = GetLastError() == 5004 || !FileIsExist(name, FILE_COMMON);   // 5004: cannot open: not there
      return false;
   }
   g_feedMissing = false;
   FeedSignal rows[];
   FeedHead head;
   bool ended = false, ok = true, first = true;
   while(!FileIsEnding(h))
   {
      string s = FileReadString(h);
      StringTrimLeft(s);
      StringTrimRight(s);
      if(s == "") continue;
      if(s == "end") { ended = true; break; }
      string f[];
      int n = StringSplit(s, ',', f);
      if(first)
      {
         first = false;
         if(!FeedHeadParse(f, n, head)) { ok = false; break; }
         continue;
      }
      if(n >= 1 && f[0] == "id") continue;   // the header
      if(n < 8) { ok = false; break; }
      int k = ArraySize(rows);
      ArrayResize(rows, k + 1);
      rows[k].id = StringToInteger(f[0]);
      rows[k].rev = f[1];
      rows[k].revNum = FeedRevNum(f[1]);
      rows[k].postedUtc = FeedTime(f[2]);
      rows[k].dir = f[3] == "buy" ? 1 : (f[3] == "sell" ? -1 : 0);
      rows[k].lo = StringToDouble(f[4]);
      rows[k].hi = StringToDouble(f[5]);
      rows[k].sl = StringToDouble(f[6]);
      rows[k].state = f[7];
      rows[k].tp1 = n > 9 ? StringToDouble(f[8]) : 0;
      rows[k].tpLast = n > 9 ? StringToDouble(f[9]) : 0;
   }
   FileClose(h);
   if(!ok || !ended || first) return false;   // first: no first line, so not the app's file
   ArraySwap(g_feed, rows);
   g_feedHead = head;
   g_feedGroupKey = head.format == 2 ? GroupKey(head.group) : "";
   g_feedWrittenUtc = head.writtenUtc;
   g_feedReadUtc = TimeGMT();
   return true;
}

// The feed row for a signal id, or -1
int FeedFind(long id)
{
   for(int i = ArraySize(g_feed) - 1; i >= 0; i--)
      if(g_feed[i].id == id) return i;
   return -1;
}
//+------------------------------------------------------------------+
