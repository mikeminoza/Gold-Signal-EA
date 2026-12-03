//+------------------------------------------------------------------+
//|                                       GoldGroupCopierChecks.mq5  |
//|  Checks GoldGroupCopier's decisions about the groups             |
//|  (GoldGroupCopier\Groups.mqh) without trading: drag it onto any  |
//|  chart, and the Experts tab shows how many checks passed. The    |
//|  Gold Signals app never installs it.                             |
//+------------------------------------------------------------------+
#property copyright "mike"
#property version   "1.00"
#property description "Checks GoldGroupCopier's group decisions (GoldGroupCopier\\Groups.mqh). Trades nothing."

#include "GoldGroupCopier\\Groups.mqh"

int g_passed = 0;
int g_failed = 0;

void Check(bool ok, string what)
{
   if(ok) { g_passed++; return; }
   g_failed++;
   Print("GoldGroupCopier check failed: ", what);
}

// A first line, split at its commas and parsed as Feed.mqh does
bool Head(string line, FeedHead &h)
{
   string f[];
   int n = StringSplit(line, ',', f);
   return FeedHeadParse(f, n, h);
}

void OnStart()
{
   // GroupKey: the app's keys (copier.group_key)
   Check(GroupKey("-1002681139854") == "772C642C", "GroupKey of -1002681139854");
   Check(GroupKey("-1001") == "23DBAFD6", "GroupKey of -1001");
   Check(GroupKey("-1002") == "22DBAE43", "GroupKey of -1002");
   Check(GroupKey("@goldvip") == "DB8ADFC8", "GroupKey of @goldvip");
   Check(GroupKey("") == "", "GroupKey of no group");
   Check(GroupKeyText(GroupKeyNum("772C642C")) == "772C642C", "a key as a number and back");
   Check(GroupKeyNum("") == 0 && GroupKeyText(0) == "", "no key is 0");

   // FeedHeadParse and FeedHeadPlaces
   FeedHead h;
   string why;
   Check(Head("feed,1,2026-12-03 09:41:07", h) && h.format == 1 && h.writtenUtc == D'2026.12.03 09:41:07' &&
         FeedHeadPlaces(h, why) && why == "", "format 1 places");
   Check(Head("feed,2,2026-12-03 09:41:07,-1002681139854,-1002681139854,limit,half", h) && h.format == 2 &&
         h.writtenUtc == D'2026.12.03 09:41:07' && h.group == "-1002681139854" && h.setupGroup == "-1002681139854" &&
         h.entry == "limit" && h.exits == "half" && FeedHeadPlaces(h, why), "the group read is the group in use: places");
   Check(Head("feed,2,2026-12-03 09:41:07,-1002681139854,,,", h) && h.format == 2 && h.group == "-1002681139854" &&
         h.setupGroup == "" && h.entry == "" && h.exits == "" && !FeedHeadPlaces(h, why) &&
         why == "no group's EA is in use in Gold Signals", "no group's EA in use: doesn't place");
   Check(Head("feed,2,2026-12-03 09:41:07,-1002,-1001,limit,half", h) && !FeedHeadPlaces(h, why) &&
         why == "Gold Signals is reading another group than the EA in use", "another group read: doesn't place");
   Check(Head("feed,2,2026-12-03 09:41:07,-1001,-1001,stop,half", h) && !FeedHeadPlaces(h, why) &&
         why == "Gold Signals sent a setup this copier doesn't know: update the copier", "an unknown setup: doesn't place");
   Check(Head("feed,2,2026-12-03 09:41:07,-1001,-1001,market,all1", h) && FeedHeadPlaces(h, why), "market, all1 places");
   Check(!Head("feed,3,2026-12-03 09:41:07,-1001,-1001,limit,half", h), "format 3 isn't read");
   Check(!Head("feed,2,2026-12-03 09:41:07", h), "format 2 without its group isn't read");
   Check(!Head("id,rev,posted_utc,direction,entry_low,entry_high,sl,state", h), "a header isn't a first line");

   // GroupKeepsLimit: which waiting limits stay
   FeedHead same, paused, one;
   double a = GroupKeyNum(GroupKey("-1001")), b = GroupKeyNum(GroupKey("-1002"));
   Check(Head("feed,2,2026-12-03 09:41:07,-1001,-1001,limit,half", same), "the -1001/-1001 line");
   Check(Head("feed,2,2026-12-03 09:41:07,-1002,-1001,limit,half", paused), "the -1002/-1001 line");
   Check(Head("feed,1,2026-12-03 09:41:07", one), "the format 1 line");
   Check(GroupKeepsLimit(same, a), "a -1001 file keeps a -1001 limit");
   Check(!GroupKeepsLimit(same, b), "a -1001 file deletes a -1002 limit");
   Check(!GroupKeepsLimit(same, 0), "a -1001 file deletes a limit of no known group");
   Check(!GroupKeepsLimit(paused, a), "a paused file (-1002 read, -1001 in use) deletes the -1001 limit");
   Check(GroupKeepsLimit(one, a) && GroupKeepsLimit(one, b) && GroupKeepsLimit(one, 0), "format 1 keeps every limit");

   // GroupLegacyApplies: copier 1.00's names count only for signals posted before the first format-2 read
   datetime t = D'2026.12.03 09:41:07';
   Check(GroupLegacyApplies(t, 0), "no format-2 read yet: 1.00's names count");
   Check(GroupLegacyApplies(t, t + 1), "posted before the first format-2 read: 1.00's names count");
   Check(!GroupLegacyApplies(t + 1, t), "posted after the first format-2 read: 1.00's names don't count");

   PrintFormat("GoldGroupCopier checks: %d passed, %d failed", g_passed, g_failed);
}
//+------------------------------------------------------------------+
