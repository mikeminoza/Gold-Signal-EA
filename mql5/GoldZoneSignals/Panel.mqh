//+------------------------------------------------------------------+
//|                                       GoldZoneSignals/Panel.mqh |
//|  The panel in the chart's top-left corner: the Auto trade button |
//|  and what the EA is doing now. It replaces the chart comment.    |
//+------------------------------------------------------------------+
// Uses from the main file: g_tester, g_zones, g_zoneBar, g_bias, g_open, g_day, g_dayCount, g_lastSignalUtc,
// g_lastSignalDir, g_check, g_checkUtc, InpPush, the session inputs, InpMaxPerDay, InpTriggerTF, InpStructureTF,
// UtcNow(), InSession(), LocalOffset(), LocalHm(), TfName(), BiasName() and Stamp(); from Trade.mqh AutoSwitchOn(),
// AutoSetOn(), AutoAlgoAllowed(), AutoToday(), AutoDailyStopHit(), AutoLastResult() and AutoMoney(); and
// AccountIsDemo() and AccountLabel() from Push.mqh.
//
// Its objects are GZS_p_bg (the background), GZS_p_title, the text rows GZS_p_0 to GZS_p_13, and the button
// GZS_btn_auto. The button only switches Auto trade ON or OFF (AutoSetOn): it never trades by itself.
// Not shown in the Strategy Tester, except in visual mode.

#define PANEL_PREFIX  "GZS_p_"
#define PANEL_BUTTON  "GZS_btn_auto"
#define PANEL_ROWS    14                    // text rows under the title: 7 lines at most, each on 2 rows at most
#define PANEL_FONT    "Segoe UI"
#define PANEL_FONT_B  "Segoe UI Semibold"
#define PANEL_PT      9                     // font size, points
#define PANEL_WRAP    480                   // a line wider than this wraps (pixels at 100% screen scaling)
#define PANEL_INDENT  "    "                // the start of a wrapped line's second row

// A solid dark block with light text, so it reads the same on a dark or a light chart
#define PANEL_BG      C'24,28,36'
#define PANEL_EDGE    C'84,92,108'
#define PANEL_TEXT    C'226,230,238'
#define PANEL_TITLE   clrWhite
#define PANEL_WARN    C'255,180,70'

string g_panelSig = "";   // what the panel shows now: PanelUpdate redraws only when it changes
int    g_panelTop = -1;   // the panel's distance from the chart's top, in pixels
string g_rowText[];       // the rows PanelUpdate is building
color  g_rowColor[];
string g_rowTip[];

bool PanelShown() { return !g_tester || MQLInfoInteger(MQL_VISUAL_MODE); }

// Pixels on this screen for a size given at 100% screen scaling (96 DPI). Text is measured in screen pixels already.
int PanelPx(double px)
{
   return (int)MathRound(px * MathMax(TerminalInfoInteger(TERMINAL_SCREEN_DPI), 96) / 96.0);
}

// A text's width or height in screen pixels, as an OBJ_LABEL draws it: TextSetFont takes the label's size in points
// times -10.
int PanelTextSize(string text, string font, bool height)
{
   uint w = 0, h = 0;
   if(!TextSetFont(font, -PANEL_PT * 10, 0) || !TextGetSize(text, w, h))
      return height ? PanelPx(16) : StringLen(text) * PanelPx(7);
   return (int)(height ? h : w);
}

int PanelTextW(string text, string font = PANEL_FONT) { return text == "" ? 0 : PanelTextSize(text, font, false); }
int PanelTextH() { return PanelTextSize("Ag", PANEL_FONT, true); }

string PanelDot() { return " " + ShortToString(0x00B7) + " "; }   // a middle dot between spaces

// Below the chart's top line (the symbol), and below the one-click trading panel when it's shown
int PanelTop() { return PanelPx(22) + (ChartGetInteger(0, CHART_SHOW_ONE_CLICK) != 0 ? PanelPx(60) : 0); }

//+------------------------------------------------------------------+
//| The text                                                         |
//+------------------------------------------------------------------+
void PanelRow(string text, color clr, string tip)
{
   int n = ArraySize(g_rowText);
   if(n >= PANEL_ROWS) return;
   ArrayResize(g_rowText, n + 1);
   ArrayResize(g_rowColor, n + 1);
   ArrayResize(g_rowTip, n + 1);
   g_rowText[n] = text;
   g_rowColor[n] = clr;
   g_rowTip[n] = tip;
}

// How many of the text's first characters fit in maxW pixels.
int PanelFit(string text, int maxW)
{
   int n = StringLen(text);
   while(n > 1 && PanelTextW(StringSubstr(text, 0, n)) > maxW) n--;
   return n;
}

// Adds a line. One wider than the panel allows wraps at a space onto a second, indented row, cut short with "..." if
// it's still too wide; the line's rows then show all of it as their tooltip.
void PanelAdd(string text, color clr = PANEL_TEXT, string tip = "")
{
   int maxW = PanelPx(PANEL_WRAP);
   if(PanelTextW(text) <= maxW) { PanelRow(text, clr, tip); return; }

   int cut = 0;   // the last space with the text before it fitting
   for(int i = StringLen(text) - 1; i > 0 && cut == 0; i--)
      if(StringGetCharacter(text, i) == ' ' && PanelTextW(StringSubstr(text, 0, i)) <= maxW) cut = i;
   string first, rest;
   if(cut > 0)
   {
      first = StringSubstr(text, 0, cut);
      rest = StringSubstr(text, cut + 1);
   }
   else
   {
      int k = PanelFit(text, maxW);
      first = StringSubstr(text, 0, k);
      rest = StringSubstr(text, k);
   }
   string second = PANEL_INDENT + rest;
   if(PanelTextW(second) > maxW)
      second = StringSubstr(second, 0, PanelFit(second, maxW - PanelTextW("..."))) + "...";
   if(tip == "") tip = text;
   PanelRow(first, clr, tip);
   PanelRow(second, clr, tip);
}

// The panel's lines under the title and the button
void PanelBuild(bool on)
{
   ArrayResize(g_rowText, 0);
   ArrayResize(g_rowColor, 0);
   ArrayResize(g_rowTip, 0);
   string dot = PanelDot();
   datetime utc = UtcNow();
   MqlDateTime d;
   TimeToStruct(utc, d);
   long login = AccountInfoInteger(ACCOUNT_LOGIN);

   // Auto trade is ON but won't trade: the Gold Signals app chose another EA (or none), or MT5 won't let the EA trade
   if(on && !g_tester && !ChoiceAllows())
      PanelAdd("Auto trade can't trade: " + ChoiceWhy(), PANEL_WARN, "Gold Signals: Settings > Which EA trades");
   else if(on && !AutoAlgoAllowed())
      PanelAdd(TerminalInfoInteger(TERMINAL_TRADE_ALLOWED)
               ? "Auto trade can't trade: \"Allow Algo Trading\" is off in the EA's settings"
               : "Auto trade can't trade: Algo Trading is off in MT5 (the toolbar button)", PANEL_WARN);

   // Account 87654321 DEMO - spread 0.25
   MqlTick t;
   string spread = SymbolInfoTick(_Symbol, t) && t.bid > 0 && t.ask > 0 ? DoubleToString(t.ask - t.bid, 2) : "-";
   if(login != 0)
      PanelAdd(StringFormat("Account %I64d %s", login, AccountIsDemo() ? "DEMO" : "REAL") + dot + "spread " + spread,
               PANEL_TEXT, "Account " + AccountLabel());
   else
      PanelAdd("Account: MT5 isn't logged in yet" + dot + "spread " + spread);

   // Push to phone: on - zones 14 - H1 structure bullish
   string push = "on";
   if(g_tester)                                                  push = "off (Strategy Tester)";
   else if(!InpPush)                                             push = "off (EA input)";
   else if(!TerminalInfoInteger(TERMINAL_MQID))                  push = "off (no MetaQuotes ID)";
   else if(!TerminalInfoInteger(TERMINAL_NOTIFICATIONS_ENABLED)) push = "off (turned off in Options)";
   bool scanned = g_zoneBar[0] != 0 || g_zoneBar[1] != 0 || g_zoneBar[2] != 0;   // zones are found on a new candle
   string market = scanned
                   ? StringFormat("zones %d", ArraySize(g_zones)) + dot + TfName(InpStructureTF) + " structure " + BiasName(g_bias)
                   : StringFormat("zones and %s structure at the next %s candle", TfName(InpStructureTF), TfName(InpTriggerTF));
   PanelAdd("Push to phone: " + push + dot + market);

   // 13:42 UTC - watching for signals; or outside them: 09:10 UTC - signals 12:00-15:30 UTC (20:00-23:30 on this PC), Mon-Fri
   string onPc = LocalOffset() == 0 ? ""
                 : " (" + LocalHm(InpStartUTC, InpStartMin) + "-" + LocalHm(InpEndUTC, InpEndMin) + " on this PC)";
   PanelAdd(TimeToString(utc, TIME_MINUTES) + " UTC" + dot +
            (InSession(utc) ? "watching for signals"
                            : StringFormat("signals %02d:%02d-%02d:%02d UTC", InpStartUTC, InpStartMin, InpEndUTC, InpEndMin) +
                              onPc + ", Mon-Fri"));

   // Last check 13:30 UTC - no signal: buy engulfing, not at a buy zone: closed $32.1 above the nearest, ...
   // Today's only: a new UTC day starts without one until its first check in the session.
   if(g_checkUtc > 0 && (long)g_checkUtc / 86400 == (long)utc / 86400)
      PanelAdd("Last check " + TimeToString(g_checkUtc, TIME_MINUTES) + " UTC" + dot + g_check);

   // Last signal: SELL 13:30 UTC - traded #123456
   if(g_lastSignalUtc > 0)
   {
      bool today = (long)g_lastSignalUtc / 86400 == (long)utc / 86400;
      string result = AutoLastResult();
      PanelAdd(StringFormat("Last signal: %s %s UTC", g_lastSignalDir > 0 ? "BUY" : "SELL",
                            today ? TimeToString(g_lastSignalUtc, TIME_MINUTES) : Stamp(g_lastSignalUtc)) +
               dot + (result == "" ? "not traded (Auto off)" : result));
   }
   else
      PanelAdd("Last signal: none since the EA started");

   // Today: 1 of 3 signals, 1 running - 1 trade - P/L $-12.40 - daily stop reached
   int signals = d.day_of_year == g_day ? g_dayCount : 0;   // the count restarts at the first candle of a new day
   string line = StringFormat("Today: %d of %d signal%s", signals, InpMaxPerDay, InpMaxPerDay == 1 ? "" : "s");
   if(ArraySize(g_open) > 0) line += StringFormat(", %d running", ArraySize(g_open));
   int trades = 0;
   double pnl = 0;
   if(login == 0)
      PanelAdd(line);
   else if(!AutoToday(trades, pnl))
      PanelAdd(line + dot + "trades: reading the history");
   else
   {
      bool stopped = pnl < 0 && AutoDailyStopHit();
      line += dot + StringFormat("%d trade%s", trades, trades == 1 ? "" : "s") + dot + "P/L " + AutoMoney(pnl);
      if(stopped) line += dot + "daily stop reached";
      PanelAdd(line, stopped ? PANEL_WARN : PANEL_TEXT);
   }
}

//+------------------------------------------------------------------+
//| The objects                                                      |
//+------------------------------------------------------------------+
// Fixed in place: not selectable, not in the object list, and no tooltip unless one is set
void PanelFixed(string name, int zorder)
{
   ObjectSetInteger(0, name, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, name, OBJPROP_BACK, false);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_SELECTED, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
   ObjectSetInteger(0, name, OBJPROP_ZORDER, zorder);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, "\n");
}

void PanelLabel(string name, string font, color clr, ENUM_ANCHOR_POINT anchor, string text)
{
   ObjectCreate(0, name, OBJ_LABEL, 0, 0, 0);
   PanelFixed(name, 2);
   ObjectSetInteger(0, name, OBJPROP_ANCHOR, anchor);
   ObjectSetString(0, name, OBJPROP_FONT, font);
   ObjectSetInteger(0, name, OBJPROP_FONTSIZE, PANEL_PT);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetString(0, name, OBJPROP_TEXT, text);
}

void PanelPlace(string name, int x, int y)
{
   ObjectSetInteger(0, name, OBJPROP_XDISTANCE, x);
   ObjectSetInteger(0, name, OBJPROP_YDISTANCE, y);
}

bool PanelExists()
{
   if(ObjectFind(0, PANEL_PREFIX + "bg") < 0 || ObjectFind(0, PANEL_PREFIX + "title") < 0 || ObjectFind(0, PANEL_BUTTON) < 0)
      return false;
   for(int i = 0; i < PANEL_ROWS; i++)
      if(ObjectFind(0, PANEL_PREFIX + (string)i) < 0) return false;
   return true;
}

// Creates the panel's objects: the background first, so the text and the button are drawn over it.
void PanelCreate()
{
   if(!PanelShown()) return;
   PanelDelete();

   string bg = PANEL_PREFIX + "bg";
   ObjectCreate(0, bg, OBJ_RECTANGLE_LABEL, 0, 0, 0);
   PanelFixed(bg, 1);
   ObjectSetInteger(0, bg, OBJPROP_BGCOLOR, PANEL_BG);
   ObjectSetInteger(0, bg, OBJPROP_BORDER_TYPE, BORDER_FLAT);
   ObjectSetInteger(0, bg, OBJPROP_COLOR, PANEL_EDGE);
   ObjectSetInteger(0, bg, OBJPROP_WIDTH, 1);

   PanelLabel(PANEL_PREFIX + "title", PANEL_FONT_B, PANEL_TITLE, ANCHOR_LEFT, "GoldZoneSignals");
   for(int i = 0; i < PANEL_ROWS; i++)
   {
      string name = PANEL_PREFIX + (string)i;
      PanelLabel(name, PANEL_FONT, PANEL_TEXT, ANCHOR_LEFT_UPPER, " ");
      ObjectSetInteger(0, name, OBJPROP_TIMEFRAMES, OBJ_NO_PERIODS);   // shown when PanelUpdate fills it
   }

   ObjectCreate(0, PANEL_BUTTON, OBJ_BUTTON, 0, 0, 0);
   PanelFixed(PANEL_BUTTON, 3);   // over the panel, for the click
   ObjectSetString(0, PANEL_BUTTON, OBJPROP_FONT, PANEL_FONT_B);
   ObjectSetInteger(0, PANEL_BUTTON, OBJPROP_FONTSIZE, PANEL_PT);
   ObjectSetInteger(0, PANEL_BUTTON, OBJPROP_COLOR, clrWhite);
   ObjectSetInteger(0, PANEL_BUTTON, OBJPROP_STATE, false);
   g_panelSig = "";
}

void PanelDelete()
{
   ObjectsDeleteAll(0, PANEL_PREFIX);
   ObjectDelete(0, PANEL_BUTTON);
   g_panelSig = "";
   ChartRedraw();
}

// Sizes and places everything for the rows PanelBuild made. The width grows in 10-pixel steps, so the panel doesn't
// twitch as the numbers change.
void PanelLayout(bool on, int top)
{
   int left = PanelPx(6), pad = PanelPx(10), gap = PanelPx(6);
   int textH = PanelTextH(), rowH = textH + PanelPx(3);
   int btnW = MathMax(PanelTextW("Auto trade: OFF", PANEL_FONT_B), PanelTextW("Auto trade: ON", PANEL_FONT_B)) + PanelPx(24);
   int btnH = textH + PanelPx(10);
   int n = ArraySize(g_rowText);

   int w = PanelTextW("GoldZoneSignals", PANEL_FONT_B) + PanelPx(24) + btnW;
   for(int i = 0; i < n; i++) w = MathMax(w, PanelTextW(g_rowText[i]));
   int step = PanelPx(10);
   w = (w + 2 * pad + step - 1) / step * step;
   int h = pad + btnH + gap + n * rowH + pad - PanelPx(3);

   string bg = PANEL_PREFIX + "bg";
   PanelPlace(bg, left, top);
   ObjectSetInteger(0, bg, OBJPROP_XSIZE, w);
   ObjectSetInteger(0, bg, OBJPROP_YSIZE, h);

   PanelPlace(PANEL_PREFIX + "title", left + pad, top + pad + btnH / 2);   // centred on the button's height

   PanelPlace(PANEL_BUTTON, left + w - pad - btnW, top + pad);
   ObjectSetInteger(0, PANEL_BUTTON, OBJPROP_XSIZE, btnW);
   ObjectSetInteger(0, PANEL_BUTTON, OBJPROP_YSIZE, btnH);
   ObjectSetString(0, PANEL_BUTTON, OBJPROP_TEXT, on ? "Auto trade: ON" : "Auto trade: OFF");
   ObjectSetInteger(0, PANEL_BUTTON, OBJPROP_BGCOLOR, on ? clrSeaGreen : clrDimGray);
   ObjectSetInteger(0, PANEL_BUTTON, OBJPROP_BORDER_COLOR, on ? C'30,100,62' : C'72,72,72');
   ObjectSetInteger(0, PANEL_BUTTON, OBJPROP_STATE, false);
   ObjectSetString(0, PANEL_BUTTON, OBJPROP_TOOLTIP,
                   on ? "Auto trade is ON: the EA trades its signals on this account. Click to turn it off "
                        "(trades already open are still managed to the end)."
                      : "Auto trade is OFF: signals only. Click to turn it on (a live account asks once to confirm).");

   int y = top + pad + btnH + gap;
   for(int i = 0; i < PANEL_ROWS; i++)
   {
      string name = PANEL_PREFIX + (string)i;
      if(i >= n)
      {
         ObjectSetInteger(0, name, OBJPROP_TIMEFRAMES, OBJ_NO_PERIODS);
         continue;
      }
      PanelPlace(name, left + pad, y + i * rowH);
      ObjectSetString(0, name, OBJPROP_TEXT, g_rowText[i]);
      ObjectSetInteger(0, name, OBJPROP_COLOR, g_rowColor[i]);
      ObjectSetString(0, name, OBJPROP_TOOLTIP, g_rowTip[i] == "" ? "\n" : g_rowTip[i]);
      ObjectSetInteger(0, name, OBJPROP_TIMEFRAMES, OBJ_ALL_PERIODS);
   }
}

// Every second, on each new trigger candle, and after the button: redraws the panel when what it shows has changed,
// and puts back any of its objects that were deleted.
void PanelUpdate()
{
   if(!PanelShown()) return;
   bool on = AutoSwitchOn();   // the button; the panel warns when it can't trade
   PanelBuild(on);
   int top = PanelTop();
   string sig = StringFormat("%d|%d", on ? 1 : 0, top);
   for(int i = 0; i < ArraySize(g_rowText); i++)
      sig += StringFormat("|%s#%d#%s", g_rowText[i], (int)g_rowColor[i], g_rowTip[i]);
   bool exists = PanelExists();
   if(exists && sig == g_panelSig) return;
   if(!exists) PanelCreate();
   g_panelSig = sig;
   g_panelTop = top;
   PanelLayout(on, top);
   ChartRedraw();
}

//+------------------------------------------------------------------+
//| The button                                                       |
//+------------------------------------------------------------------+
// Switches Auto trade; AutoSetOn asks to confirm on a live account. Nothing is traded here: the next signal is.
void PanelClick()
{
   ObjectSetInteger(0, PANEL_BUTTON, OBJPROP_STATE, false);   // MT5 leaves a clicked button pressed
   ChartRedraw();
   bool turnOn = !AutoSwitchOn();
   string why = "";
   if(!AutoSetOn(turnOn, why))
      Alert(StringFormat("Auto trade %s: %s", turnOn ? "not turned on" : "not turned off", why));
   g_panelSig = "";   // show the new state now
   PanelUpdate();
}

// From OnChartEvent
void PanelOnChartEvent(const int id, const string &sparam)
{
   if(id == CHARTEVENT_OBJECT_CLICK && sparam == PANEL_BUTTON)
      PanelClick();
   else if(id == CHARTEVENT_CHART_CHANGE && PanelShown() && PanelTop() != g_panelTop)
      PanelUpdate();   // the one-click trading panel was shown or hidden: move below it
}
//+------------------------------------------------------------------+
