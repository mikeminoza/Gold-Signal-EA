//+------------------------------------------------------------------+
//|                                     GoldGroupCopier/Groups.mqh   |
//|  Which group's signals the copier may trade: the first line of   |
//|  the app's signals file, the groups' keys, which waiting limits  |
//|  stay. Pure: no trades, no files, no global variables, so the    |
//|  checks script GoldGroupCopierChecks.mq5 can test it alone.      |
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
   return (entry == "limit" || entry == "market") && (exits == "half" || exits == "all1");
}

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
