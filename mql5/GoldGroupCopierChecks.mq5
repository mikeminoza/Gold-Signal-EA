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

   // SetupLevels: the app's grader's levels. Its signal A, in at 100 with the SL at 96, closes half at 104 and the
   // rest at 108
   double half, tp;
   Check(SetupLevels(+1, 100.0, 96.0, "half", half, tp) && half == 104.0 && tp == 108.0, "half: half at 1x, the rest at 2x");
   Check(SetupLevels(+1, 100.0, 96.0, "all1", half, tp) && half == 0 && tp == 104.0, "all1: all at 1x, no half step");
   Check(SetupLevels(-1, 100.0, 104.0, "all1", half, tp) && half == 0 && tp == 96.0, "a sell's all1: all at 1x, below");
   Check(SetupLevels(-1, 100.0, 104.0, "half", half, tp) && half == 96.0 && tp == 92.0, "a sell's half: half at 96, the rest at 92");
   Check(!SetupLevels(+1, 100.0, 101.0, "half", half, tp), "a buy's SL above its entry has no levels");
   Check(!SetupLevels(+1, 100.0, 96.0, "third", half, tp), "exits this copier doesn't know have no levels");
   // "group": the group's own TPs, as the app's grader's "own_tps"
   Check(GroupSetupKnown("limit", "group") && GroupSetupKnown("market", "group"), "group: a setup this copier knows");
   Check(SetupLevels(+1, 100.0, 94.0, "group", half, tp, 104.0, 116.0) && half == 104.0 && tp == 116.0, "group: half at their TP1, the rest at their last TP");
   Check(SetupLevels(-1, 100.0, 106.0, "group", half, tp, 96.0, 84.0) && half == 96.0 && tp == 84.0, "a sell's group: half at 96, the rest at 84");
   Check(SetupLevels(+1, 100.0, 94.0, "group", half, tp, 104.0, 104.0) && half == 0 && tp == 104.0, "group, one TP: all there, no half step");
   Check(SetupLevels(+1, 105.3, 94.0, "group", half, tp, 104.0, 116.0) && half == 0 && tp == 116.0, "group, in past their TP1: all at their last TP");
   Check(!SetupLevels(+1, 117.0, 94.0, "group", half, tp, 104.0, 116.0), "group, in past every TP: no levels");
   Check(SetupLevels(+1, 100.0, 96.0, "group", half, tp) && half == 104.0 && tp == 108.0, "group, a signal without a TP: half's levels");
   Check(SetupWords("limit", "group") == "at their price, half at their TP1, rest at their last TP", "group: the app's words");

   // MarketTooLate: at the market only within 5 minutes of the post
   Check(!MarketTooLate(t, t + 300), "read 5 min after the post: at the market");
   Check(MarketTooLate(t, t + 301), "read 5 min 1 s after the post: too late for the market");

   // SetupWords: the app's words for the setup (easetup.Setup.label)
   Check(SetupWords("market", "all1") == "at the market, all at 1x", "the words for market, all1");
   Check(SetupWords("limit", "half") == "at their price, half at 1x, rest at 2x", "the words for limit, half");

   PrintFormat("GoldGroupCopier checks: %d passed, %d failed", g_passed, g_failed);
}
//+------------------------------------------------------------------+
