//+------------------------------------------------------------------+
//|                                                       Choice.mqh |
//|  Which EA trades: the switch in the Gold Signals app's Settings. |
//|  The app writes it; this EA only reads it.                       |
//+------------------------------------------------------------------+
// GoldGroupCopier and GoldZoneSignals carry this same file, byte for byte (a test checks). Each main file defines
// CHOICE_ME before including it: "copier" or "zone".
//
// The app writes Common\Files\GoldSignals\ea_choice.txt to a temporary file, then moves it over, so it's never read
// half-written. ASCII, one key=value per line:
//   version=1
//   use=copier                      none, copier or zone
//   time_utc=2026-12-03 09:41:07    when the app wrote it
//
// Read every second, live only: the Strategy Tester ignores the switch.
//   No file:          allowed, as before the switch existed (an EA on a PC without the app is unchanged).
//   Unreadable file:  the last value read stays; until a first good read (the EA just started), not allowed.
//   Unknown value:    not allowed.

#ifndef CHOICE_FILE   // a test can point it at its own file
#define CHOICE_FILE "GoldSignals\\ea_choice.txt"
#endif

#define CHOICE_UNREAD "-"   // not read yet: the file is there but busy, empty or without use=, since the EA started

string g_choiceUse = CHOICE_UNREAD;   // "" when there's no file, else the last good use= value ("?" when it was empty)

// Reads the app's choice. False, with g_choiceUse unchanged, when the file is there but can't be read or has no use=
// line. A missing file sets g_choiceUse to "".
bool ChoiceRead()
{
   int h = FileOpen(CHOICE_FILE, FILE_READ | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(h == INVALID_HANDLE)
   {
      if(FileIsExist(CHOICE_FILE, FILE_COMMON)) return false;   // there but busy: keep the last value
      g_choiceUse = "";
      return true;
   }
   string use = "";
   bool found = false;
   while(!FileIsEnding(h))
   {
      string s = FileReadString(h);
      StringTrimLeft(s);
      StringTrimRight(s);
      if(StringFind(s, "use=") != 0) continue;
      use = StringSubstr(s, 4);
      StringTrimLeft(use);
      StringTrimRight(use);
      found = true;
      break;
   }
   FileClose(h);
   if(!found) return false;
   g_choiceUse = use == "" ? "?" : use;   // an empty use= is an unknown value, not "no file"
   return true;
}

// True when the app lets this EA trade: no file, or this EA is the one chosen. Not before a first good read.
bool ChoiceAllows() { return g_choiceUse == "" || g_choiceUse == CHOICE_ME; }

// False until the first good read: the choice isn't known, so nothing is placed, and nothing is deleted either.
bool ChoiceKnown() { return g_choiceUse != CHOICE_UNREAD; }

// Why the app doesn't let this EA trade, for the panel, the pushes and the trade records.
string ChoiceWhy()
{
   if(g_choiceUse == "copier") return "GoldGroupCopier is chosen in Gold Signals";
   if(g_choiceUse == "zone")   return "GoldZoneSignals is chosen in Gold Signals";
   if(g_choiceUse == "none")   return "no EA is chosen in Gold Signals";
   if(g_choiceUse == "")       return "";
   if(g_choiceUse == CHOICE_UNREAD) return "Gold Signals' EA choice can't be read yet";
   if(g_choiceUse == "?")      return "Gold Signals' EA choice file names no EA";
   return "Gold Signals chose an EA this version doesn't know: update this EA";
}
//+------------------------------------------------------------------+
