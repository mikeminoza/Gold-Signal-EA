//+------------------------------------------------------------------+
//|                                     GoldGroupCopier/Groups.mqh   |
//|  Which group's signals the copier may trade: the first line of   |
//|  the app's signals file, the groups' keys, which waiting limits  |
//|  stay, the setup's levels and its market window. Pure: no        |
//|  trades, no files, no global variables, so the checks script     |
//|  GoldGroupCopierChecks.mq5 can test it alone.                    |
//+------------------------------------------------------------------+
// The app reads one Telegram group at a time, and the group whose EA is in use (on the app's EA page) may be another.
// The first line of group_signals.csv names both (format 2), then the EA's setup:
//   feed,2,2026-12-03 09:41:07,-1002681139854,-1002681139854,limit,half   written (UTC), the group read (its signals
//                                                                         follow), the group whose EA is in use,
//                                                                         its entry and exits
//   feed,2,2026-12-03 09:41:07,-1002681139854,,,                          no group's EA is in use
//   feed,1,2026-12-03 09:41:07                                            an app from before the EA page: the
//                                                                         inputs are the setup
// Telegram numbers messages per group, so two groups can both have a signal 812: the copier keeps each group's apart
// by its key, GroupKey(group), the same as the app's copier.group_key.
// The setup is the way the app's EA page replayed the group's old signals best (the app's easetup): the entry is
// "limit" (a limit at their first price for an hour) or "market" (at the market, within MARKET_WITHIN_SECS of the
// post); the exits are "half" (half closed and the SL moved to entry at 1x the risk, the rest at 2x), "all1" (all
// at 1x the risk) or "group" (the group's own TPs: half closed and the SL moved to entry at their first TP, the rest
// at their last TP; the user picks it on the EA's page). Each uses their SL and closes 24 hours after the post at the
// latest. Under "group" each signal's line ends with their first and last TP (Feed.mqh).

// The setup's market entry only this long after the post (the app's "late"): later, it would be another trade than
// the one the app replayed
#define MARKET_WITHIN_SECS 300

// The file's first line
struct FeedHead
{
   int      format;       // 1 or 2 (0: no complete file read yet)
   datetime writtenUtc;   // when the app wrote the file, by its own clock (UTC)
   string   group;        // format 2: the group the app reads, whose signals the file holds
   string   setupGroup;   // format 2: the group whose EA is in use, "" when none is
   string   entry;        // format 2: that EA's entry, limit or market ("" when none is in use)
   string   exits;        // format 2: its exits, half or all1
};

// "2026-12-03 09:41:02" (UTC) as a datetime
datetime FeedTime(string s)
{
   string t = s;
   StringReplace(t, "-", ".");
   return StringToTime(t);
}

// The file's first line, split at its commas (n fields), into `h`: feed,1,<written> or
// feed,2,<written>,<group>[,<setup group>,<entry>,<exits>]. MQL's StringSplit may drop empty fields at the end of a
// line, so the fields after the group count as "" when they're missing. False when it's neither.
bool FeedHeadParse(string &f[], int n, FeedHead &h)
{
   if(n < 3 || f[0] != "feed") return false;
   if(f[1] == "1")
   {
      h.format = 1;
      h.writtenUtc = FeedTime(f[2]);
      h.group = "";
      h.setupGroup = "";
      h.entry = "";
      h.exits = "";
      return true;
   }
   if(f[1] != "2" || n < 4) return false;
   h.format = 2;
   h.writtenUtc = FeedTime(f[2]);
   h.group = f[3];
   h.setupGroup = "";
   h.entry = "";
   h.exits = "";
   if(n > 4) h.setupGroup = f[4];
   if(n > 5) h.entry = f[5];
   if(n > 6) h.exits = f[6];
   return true;
}

// The setups this copier knows: the app's easetup.ENTRIES and EXITS
bool GroupSetupKnown(string entry, string exits)
{
   return (entry == "limit" || entry == "market") && (exits == "half" || exits == "all1" || exits == "group");
}

// The setup's words, as the app's EA page shows them (easetup.Setup.label): "at the market, all at 1x"
string SetupWords(string entry, string exits)
{
   string e = entry, x = exits;   // one this copier doesn't know is shown as it was sent
   if(entry == "limit")       e = "at their price";
   else if(entry == "market") e = "at the market";
   if(exits == "half")        x = "half at 1x, rest at 2x";
   else if(exits == "all1")   x = "all at 1x";
   else if(exits == "group")  x = "half at their TP1, rest at their last TP";
   return e + ", " + x;
}

// The levels of a trade in at `entry` with the SL `sl` (dir +1 buy, -1 sell), as the app's replay grades the exits:
// "half" closes half at 1x the risk (`half`) and the rest at 2x (`tp`); "all1" closes all at 1x (`tp`), with no half
// step (`half` 0). The risk is entry to SL. False when the SL isn't on the losing side or the exits aren't known.
// "group" uses the signal's own TPs, `tp1` its first and `tpLast` its last (0: it has none), as the app's grader does
// (exits "own_tps"): half at their first TP and the rest at their last. Only a TP beyond the entry counts: with one
// left (a signal with one TP, or a market entry already past the first) all closes there, with no half step; with
// none left it's false. A signal without a TP ("TP: open") gets "half"'s levels.
bool SetupLevels(int dir, double entry, double sl, string exits, double &half, double &tp, double tp1 = 0, double tpLast = 0)
{
   half = 0;
   tp = 0;
   double risk = (entry - sl) * dir;
   if(dir == 0 || risk <= 0) return false;
   if(exits == "half")
   {
      half = entry + dir * risk;
      tp = entry + dir * 2 * risk;
      return true;
   }
   if(exits == "all1")
   {
      tp = entry + dir * risk;
      return true;
   }
   if(exits == "group")
   {
      if(tp1 <= 0 && tpLast <= 0)
      {
         half = entry + dir * risk;
         tp = entry + dir * 2 * risk;
         return true;
      }
      bool first = tp1 > 0 && (tp1 - entry) * dir > 0;
      bool last = tpLast > 0 && (tpLast - entry) * dir > 0;
      if(first && last && (tpLast - tp1) * dir > 0) { half = tp1; tp = tpLast; return true; }
      if(last)  { tp = tpLast; return true; }
      if(first) { tp = tp1; return true; }
      return false;   // the entry is at or past every TP of theirs
   }
   return false;
}

// Whether a signal posted at `postedUtc` is too late, at `nowUtc`, for the setup's market entry: more than
// MARKET_WITHIN_SECS after the post
bool MarketTooLate(datetime postedUtc, datetime nowUtc) { return nowUtc - postedUtc > MARKET_WITHIN_SECS; }

// Whether the copier may place the file's signals. Format 1 always may: its inputs are the setup. Format 2 may only
// when the group the app reads is the group whose EA is in use, with a setup this copier knows; else `why` says why.
bool FeedHeadPlaces(const FeedHead &h, string &why)
{
   why = "";
   if(h.format != 2) return true;
   if(h.setupGroup == "")                        why = "no group's EA is in use in Gold Signals";
   else if(h.setupGroup != h.group)              why = "Gold Signals is reading another group than the EA in use";
   else if(!GroupSetupKnown(h.entry, h.exits))   why = "Gold Signals sent a setup this copier doesn't know: update the copier";
   else return true;
   return false;
}

// A group's key: FNV-1a (32 bits) over its UTF-8 bytes, as 8 hex digits, e.g. "772C642C" for "-1002681139854" (the
// app's copier.group_key, and the maths of Trade.mqh's AutoServerHash). "" for no group.
string GroupKey(string group)
{
   if(group == "") return "";
   uchar b[];
   int n = StringToCharArray(group, b, 0, WHOLE_ARRAY, CP_UTF8) - 1;   // without the ending 0
   uint h = (uint)2166136261;
   for(int i = 0; i < n; i++)
   {
      h ^= b[i];
      h *= 16777619;
   }
   return StringFormat("%08X", h);
}

// A key as a number, for MT5's global variables (which hold numbers only): 0 to 4294967295, exact in a double. 0 for "".
double GroupKeyNum(string key)
{
   double v = 0;
   int n = StringLen(key);
   for(int i = 0; i < n; i++)
   {
      ushort c = StringGetCharacter(key, i);
      int d = c >= '0' && c <= '9' ? c - '0' : (c >= 'A' && c <= 'F' ? c - 'A' + 10 : (c >= 'a' && c <= 'f' ? c - 'a' + 10 : 0));
      v = v * 16 + d;
   }
   return v;
}

// GroupKeyNum's number as the key again: "772C642C". "" for 0 (not known).
string GroupKeyText(double num)
{
   if(num < 0.5 || num > 4294967295.5) return "";
   return StringFormat("%08X", (uint)(long)MathRound(num));
}

// Whether a waiting limit of the group `limitGroup` (its GroupKeyNum, 0 when not known) stays under this file.
// Format 1 keeps every limit, as copier 1.00 did. Format 2 keeps a limit only while the file places and the limit is
// the read group's: switching groups, or pausing, deletes the others.
bool GroupKeepsLimit(const FeedHead &h, double limitGroup)
{
   if(h.format != 2) return true;
   string why;
   if(!FeedHeadPlaces(h, why)) return false;
   return limitGroup > 0 && limitGroup == GroupKeyNum(GroupKey(h.group));
}

// Whether copier 1.00's names and order comments, which have no group key, count for a signal posted at `postedUtc`.
// `v2Utc` is when this copier first read a format-2 file (0: not yet). 1.00 can only have placed a signal posted
// before then, so a limit or trade it placed in the last hour isn't placed again; a 1.00 name with the same id from
// weeks ago doesn't block another group's newer signal.
bool GroupLegacyApplies(datetime postedUtc, datetime v2Utc) { return v2Utc == 0 || postedUtc < v2Utc; }
//+------------------------------------------------------------------+
