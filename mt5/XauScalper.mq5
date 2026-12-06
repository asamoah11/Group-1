//+------------------------------------------------------------------+
//|                                                   XauScalper.mq5 |
//|  XAUUSD burst scalper with hard risk limits.                     |
//|                                                                  |
//|  Decision rules mirror scalper/backtest.py in this repository:   |
//|    signal  mid price moved >= Trigger dollars within WindowSec   |
//|    entry   market order, up to MaxPositions stacked one way      |
//|    exit    take profit, stop loss or time stop, per position     |
//|    safety  spread filter, session, daily loss limit, trade cap   |
//|                                                                  |
//|  All distances are in dollars of gold price (0.20 = 20 cents).   |
//|  The inputs are ceilings: the optional params file written by    |
//|  the supervisor can tune the strategy but can never raise lot    |
//|  size, position count, stop distance or the daily loss limit     |
//|  above the values typed into this dialog.                        |
//+------------------------------------------------------------------+
#property copyright "Group-1"
#property version   "1.00"
#property description "XAUUSD burst scalper with daily loss limit and kill switch."

#include <Trade\Trade.mqh>

enum ENUM_SCALP_MODE
  {
   SCALP_MOMENTUM = 0,   // Momentum: trade with the burst
   SCALP_FADE     = 1    // Fade: trade against the burst
  };

input group "=== Strategy ==="
input ENUM_SCALP_MODE InpMode             = SCALP_MOMENTUM; // Mode
input double          InpLots             = 0.01;   // Lot size per position (ceiling)
input int             InpMaxPositions     = 3;      // Max stacked positions (ceiling)
input double          InpWindowSec        = 3.0;    // Burst look-back, seconds
input double          InpTrigger          = 0.25;   // Burst size that fires a signal, $
input int             InpMinTicks         = 3;      // Min ticks inside the look-back
input double          InpAddSpacing       = 0.05;   // Min distance between stacked entries, $
input double          InpMinEntryGapSec   = 1.0;    // Min seconds between entries
input double          InpTakeProfit       = 0.20;   // Take profit per position, $
input double          InpStopLoss         = 0.60;   // Stop loss per position, $ (ceiling)
input double          InpMaxHoldSec       = 30.0;   // Time stop, seconds (0 = off)

input group "=== Safety ==="
input double          InpMaxSpread        = 0.35;   // Max spread to open a trade, $ (ceiling)
input int             InpSessionStartHour = 7;      // Session start hour, UTC
input int             InpSessionEndHour   = 20;     // Session end hour, UTC
input int             InpServerUtcOffset  = 2;      // Server time minus UTC, hours (tester only)
input double          InpDailyLossLimit   = 10.0;   // Daily loss limit, account currency (ceiling)
input int             InpMaxTradesPerDay  = 300;    // Max entries per day (ceiling)
input double          InpCooldownLossSec  = 10.0;   // Pause after a losing trade, seconds
input double          InpMinEquity        = 0.0;    // Stop for good below this equity (0 = off)

input group "=== Plumbing ==="
input long            InpMagic            = 20261206; // Magic number
input int             InpSlippagePoints   = 30;     // Max slippage, points
input bool            InpUseParamsFile    = true;   // Read Files\<folder>\params.txt
input string          InpFolder           = "XauScalper"; // Folder under MQL5\Files

struct SParams
  {
   bool              enabled;
   bool              close_all;
   int               mode;
   double            lots;
   int               max_positions;
   double            window_s;
   double            trigger;
   int               min_ticks;
   double            add_spacing;
   double            min_entry_gap_s;
   double            take_profit;
   double            stop_loss;
   double            max_hold_s;
   double            max_spread;
   int               session_start_h;
   int               session_end_h;
   double            daily_loss_limit;
   int               max_trades_per_day;
   double            cooldown_loss_s;
  };

#define TICK_BUF   8192
#define CLOSE_BUF  64

CTrade  g_trade;
SParams g_base;                  // from the inputs
SParams g_p;                     // in effect (inputs, then params file, then clamps)

long    g_tickMsc[TICK_BUF];
double  g_tickMid[TICK_BUF];
int     g_tickHead  = 0;
int     g_tickCount = 0;

ulong   g_closeTicket[CLOSE_BUF];
string  g_closeReason[CLOSE_BUF];
ulong   g_closeAtMs[CLOSE_BUF];
int     g_closeNext = 0;

long    g_day            = -1;
double  g_dayRealized    = 0.0;
int     g_dayTrades      = 0;
bool    g_recalc         = true;
bool    g_halted         = false;
bool    g_haltedForGood  = false;
string  g_haltReason     = "";
long    g_lastEntryMsc   = 0;
double  g_lastEntryPrice = 0.0;
long    g_lastLossMsc    = 0;
long    g_blockUntilMsc  = 0;
ulong   g_lastStopTryMs  = 0;
string  g_lastError      = "";
long    g_lastErrorUnix  = 0;
bool    g_isTester       = false;
bool    g_paramsLoaded   = false;
bool    g_hedging        = true;
int     g_openCount      = 0;
double  g_floating       = 0.0;
double  g_lastSpread     = 0.0;
double  g_lastMomentum   = 0.0;

//+------------------------------------------------------------------+
//| Helpers                                                          |
//+------------------------------------------------------------------+
double ClampD(const double v, const double lo, const double hi)
  {
   if(v < lo)
      return lo;
   if(v > hi)
      return hi;
   return v;
  }

int ClampI(const int v, const int lo, const int hi)
  {
   if(v < lo)
      return lo;
   if(v > hi)
      return hi;
   return v;
  }

string FilePath(const string name)
  {
   return InpFolder + "\\" + name;
  }

void SetError(const string text)
  {
   g_lastError     = text;
   g_lastErrorUnix = (long)TimeCurrent();
  }

bool RetcodeDone(const uint rc)
  {
   return (rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_DONE_PARTIAL || rc == TRADE_RETCODE_PLACED);
  }

double NormalizeLots(const double lots)
  {
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double vmin = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double vmax = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   if(step <= 0.0)
      step = 0.01;
   double v = MathFloor(lots / step + 1e-9) * step;
   if(v < vmin)
      v = vmin;
   if(v > vmax)
      v = vmax;
   return NormalizeDouble(v, 2);
  }

//--- keep every tunable inside the ceilings set by the inputs
void ClampParams(SParams &p)
  {
   p.lots               = NormalizeLots(MathMin(p.lots, InpLots));
   p.max_positions      = ClampI(p.max_positions, 1, (InpMaxPositions > 1) ? InpMaxPositions : 1);
   if(!g_hedging)
      p.max_positions   = 1;
   p.window_s           = ClampD(p.window_s, 0.2, 120.0);
   p.trigger            = ClampD(p.trigger, 0.02, 100.0);
   p.min_ticks          = ClampI(p.min_ticks, 1, 1000);
   p.add_spacing        = ClampD(p.add_spacing, 0.0, 50.0);
   p.min_entry_gap_s    = ClampD(p.min_entry_gap_s, 0.2, 3600.0);
   p.take_profit        = ClampD(p.take_profit, 0.02, 100.0);
   p.stop_loss          = ClampD(p.stop_loss, 0.05, MathMax(0.05, InpStopLoss));
   p.max_hold_s         = ClampD(p.max_hold_s, 0.0, 86400.0);
   p.max_spread         = ClampD(p.max_spread, 0.0, InpMaxSpread);
   p.session_start_h    = ClampI(p.session_start_h, 0, 24);
   p.session_end_h      = ClampI(p.session_end_h, 0, 24);
   if(InpDailyLossLimit > 0.0)
      p.daily_loss_limit = ClampD(p.daily_loss_limit, 0.01, InpDailyLossLimit);
   p.max_trades_per_day = ClampI(p.max_trades_per_day, 0, (InpMaxTradesPerDay > 0) ? InpMaxTradesPerDay : 0);
   p.cooldown_loss_s    = ClampD(p.cooldown_loss_s, 0.0, 86400.0);
  }

void ParamsFromInputs(SParams &p)
  {
   p.enabled            = true;
   p.close_all          = false;
   p.mode               = (int)InpMode;
   p.lots               = InpLots;
   p.max_positions      = InpMaxPositions;
   p.window_s           = InpWindowSec;
   p.trigger            = InpTrigger;
   p.min_ticks          = InpMinTicks;
   p.add_spacing        = InpAddSpacing;
   p.min_entry_gap_s    = InpMinEntryGapSec;
   p.take_profit        = InpTakeProfit;
   p.stop_loss          = InpStopLoss;
   p.max_hold_s         = InpMaxHoldSec;
   p.max_spread         = InpMaxSpread;
   p.session_start_h    = InpSessionStartHour;
   p.session_end_h      = InpSessionEndHour;
   p.daily_loss_limit   = InpDailyLossLimit;
   p.max_trades_per_day = InpMaxTradesPerDay;
   p.cooldown_loss_s    = InpCooldownLossSec;
  }

void ApplyParam(SParams &p, const string key, const string val)
  {
   double d = StringToDouble(val);
   int    n = (int)StringToInteger(val);
   if(key == "enabled")
      p.enabled = (n != 0);
   else if(key == "close_all")
      p.close_all = (n != 0);
   else if(key == "mode")
      p.mode = (val == "fade" || val == "1") ? (int)SCALP_FADE : (int)SCALP_MOMENTUM;
   else if(key == "lots")
      p.lots = d;
   else if(key == "max_positions")
      p.max_positions = n;
   else if(key == "window_s")
      p.window_s = d;
   else if(key == "trigger")
      p.trigger = d;
   else if(key == "min_ticks")
      p.min_ticks = n;
   else if(key == "add_spacing")
      p.add_spacing = d;
   else if(key == "min_entry_gap_s")
      p.min_entry_gap_s = d;
   else if(key == "take_profit")
      p.take_profit = d;
   else if(key == "stop_loss")
      p.stop_loss = d;
   else if(key == "max_hold_s")
      p.max_hold_s = d;
   else if(key == "max_spread")
      p.max_spread = d;
   else if(key == "session_start_h")
      p.session_start_h = n;
   else if(key == "session_end_h")
      p.session_end_h = n;
   else if(key == "daily_loss_limit")
      p.daily_loss_limit = d;
   else if(key == "max_trades_per_day")
      p.max_trades_per_day = n;
   else if(key == "cooldown_after_loss_s")
      p.cooldown_loss_s = d;
  }

//--- params.txt holds key=value lines; a missing key falls back to the input
void LoadParams()
  {
   SParams p = g_base;
   if(InpUseParamsFile && !g_isTester)
     {
      string name = FilePath("params.txt");
      if(FileIsExist(name))
        {
         int h = FileOpen(name, FILE_READ | FILE_TXT | FILE_ANSI | FILE_SHARE_READ | FILE_SHARE_WRITE);
         if(h == INVALID_HANDLE)
           {
            // The file exists but is busy. Falling back to the inputs here could
            // switch a stopped bot back on, so keep the last settings that were read.
            if(g_paramsLoaded)
               return;
            p.enabled = false;         // never read yet: stay flat until it can be
           }
         else
           {
            while(!FileIsEnding(h))
              {
               string line = FileReadString(h);
               StringTrimLeft(line);
               StringTrimRight(line);
               if(StringLen(line) == 0 || StringGetCharacter(line, 0) == '#')
                  continue;
               int eq = StringFind(line, "=");
               if(eq <= 0)
                  continue;
               string key = StringSubstr(line, 0, eq);
               string val = StringSubstr(line, eq + 1);
               StringTrimLeft(key);
               StringTrimRight(key);
               StringTrimLeft(val);
               StringTrimRight(val);
               StringToLower(key);
               StringToLower(val);
               ApplyParam(p, key, val);
              }
            FileClose(h);
           }
        }
     }
   ClampParams(p);
   g_p = p;
   g_paramsLoaded = true;
  }

void AppendLine(const string name, const string line)
  {
   int h = FileOpen(name, FILE_READ | FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(h == INVALID_HANDLE)
     {
      SetError("cannot write " + name + " (is it open in another program?)");
      return;
     }
   FileSeek(h, 0, SEEK_END);
   FileWriteString(h, line + "\r\n");
   FileClose(h);
  }

string StateText()
  {
   if(g_haltedForGood)
      return "stopped: " + g_haltReason;
   if(g_halted)
      return "halted today: " + g_haltReason;
   if(!g_p.enabled)
      return "disabled by params file";
   return "running";
  }

void WriteStatus()
  {
   if(g_isTester)
      return;
   string s = "";
   s += "updated=" + TimeToString(TimeCurrent(), TIME_DATE | TIME_SECONDS) + "\r\n";
   s += "updated_unix=" + IntegerToString((long)TimeCurrent()) + "\r\n";
   s += "symbol=" + _Symbol + "\r\n";
   s += "account=" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "\r\n";
   s += "state=" + StateText() + "\r\n";
   s += "balance=" + DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2) + "\r\n";
   s += "equity=" + DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 2) + "\r\n";
   s += "day_realized=" + DoubleToString(g_dayRealized, 2) + "\r\n";
   s += "day_floating=" + DoubleToString(g_floating, 2) + "\r\n";
   s += "day_trades=" + IntegerToString(g_dayTrades) + "\r\n";
   s += "open_positions=" + IntegerToString(g_openCount) + "\r\n";
   s += "spread=" + DoubleToString(g_lastSpread, 2) + "\r\n";
   s += "mode=" + ((g_p.mode == (int)SCALP_FADE) ? "fade" : "momentum") + "\r\n";
   s += "lots=" + DoubleToString(g_p.lots, 2) + "\r\n";
   s += "max_positions=" + IntegerToString(g_p.max_positions) + "\r\n";
   s += "window_s=" + DoubleToString(g_p.window_s, 2) + "\r\n";
   s += "trigger=" + DoubleToString(g_p.trigger, 2) + "\r\n";
   s += "take_profit=" + DoubleToString(g_p.take_profit, 2) + "\r\n";
   s += "stop_loss=" + DoubleToString(g_p.stop_loss, 2) + "\r\n";
   s += "max_hold_s=" + DoubleToString(g_p.max_hold_s, 1) + "\r\n";
   s += "max_spread=" + DoubleToString(g_p.max_spread, 2) + "\r\n";
   s += "daily_loss_limit=" + DoubleToString(g_p.daily_loss_limit, 2) + "\r\n";
   s += "max_trades_per_day=" + IntegerToString(g_p.max_trades_per_day) + "\r\n";
   s += "last_error=" + g_lastError + "\r\n";
   s += "last_error_unix=" + IntegerToString(g_lastErrorUnix) + "\r\n";
   int h = FileOpen(FilePath("status.txt"), FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_SHARE_READ);
   if(h == INVALID_HANDLE)
      return;
   FileWriteString(h, s);
   FileClose(h);
  }

void ShowComment()
  {
   if(g_isTester && !MQLInfoInteger(MQL_VISUAL_MODE))
      return;
   string s = "XauScalper: " + StateText() + "\n";
   s += StringFormat("Today: realized %.2f, floating %.2f, entries %d of %d\n",
                     g_dayRealized, g_floating, g_dayTrades, g_p.max_trades_per_day);
   s += StringFormat("Open positions %d of %d, spread %.2f (max %.2f), burst %.2f (trigger %.2f)\n",
                     g_openCount, g_p.max_positions, g_lastSpread, g_p.max_spread,
                     g_lastMomentum, g_p.trigger);
   s += StringFormat("Lot %.2f, take profit %.2f, stop loss %.2f, daily loss limit %.2f\n",
                     g_p.lots, g_p.take_profit, g_p.stop_loss, g_p.daily_loss_limit);
   if(g_lastError != "")
      s += "Last error: " + g_lastError + "\n";
   Comment(s);
  }

//+------------------------------------------------------------------+
//| Tick buffer and burst measurement                                |
//+------------------------------------------------------------------+
void PushTick(const long msc, const double mid)
  {
   g_tickMsc[g_tickHead] = msc;
   g_tickMid[g_tickHead] = mid;
   g_tickHead = (g_tickHead + 1) % TICK_BUF;
   if(g_tickCount < TICK_BUF)
      g_tickCount++;
  }

//--- change in mid price since the oldest tick inside the look-back window
double Burst(const long nowMsc, const double mid, int &ticksInWindow)
  {
   long   cutoff = nowMsc - (long)MathRound(g_p.window_s * 1000.0);
   double oldest = mid;
   int    cnt    = 0;
   for(int k = 1; k < g_tickCount; k++)
     {
      int idx = (g_tickHead - 1 - k + 2 * TICK_BUF) % TICK_BUF;
      if(g_tickMsc[idx] < cutoff)
         break;
      oldest = g_tickMid[idx];
      cnt++;
     }
   ticksInWindow = cnt;
   return mid - oldest;
  }

bool InSession(const datetime serverTime)
  {
   // Live, the offset is measured, so it follows the broker's summer-time
   // change. The tester has no real UTC clock, so it uses the input.
   long offset = (long)InpServerUtcOffset * 3600;
   if(!g_isTester)
      offset = (long)MathRound((double)(TimeTradeServer() - TimeGMT()) / 1800.0) * 1800;
   long utc = (long)serverTime - offset;
   int  h   = (int)((utc / 3600) % 24);
   if(h < 0)
      h += 24;
   if(g_p.session_start_h <= g_p.session_end_h)
      return (h >= g_p.session_start_h && h < g_p.session_end_h);
   return (h >= g_p.session_start_h || h < g_p.session_end_h);
  }

bool TradingAllowed()
  {
   if(!TerminalInfoInteger(TERMINAL_TRADE_ALLOWED))
      return false;
   if(!MQLInfoInteger(MQL_TRADE_ALLOWED))
      return false;
   if(!AccountInfoInteger(ACCOUNT_TRADE_ALLOWED))
      return false;
   if(!AccountInfoInteger(ACCOUNT_TRADE_EXPERT))
      return false;
   return true;
  }

//+------------------------------------------------------------------+
//| Closing positions                                                |
//+------------------------------------------------------------------+
string CloseReasonFor(const ulong ticket)
  {
   for(int i = 0; i < CLOSE_BUF; i++)
      if(g_closeTicket[i] == ticket)
         return g_closeReason[i];
   return "";
  }

bool CloseRequestedRecently(const ulong ticket)
  {
   ulong now = GetTickCount64();
   for(int i = 0; i < CLOSE_BUF; i++)
      if(g_closeTicket[i] == ticket && now - g_closeAtMs[i] < 1000)
         return true;
   return false;
  }

void RememberClose(const ulong ticket, const string reason)
  {
   for(int i = 0; i < CLOSE_BUF; i++)
      if(g_closeTicket[i] == ticket)
        {
         g_closeAtMs[i] = GetTickCount64();
         return;                       // keep the first reason
        }
   g_closeTicket[g_closeNext] = ticket;
   g_closeReason[g_closeNext] = reason;
   g_closeAtMs[g_closeNext]   = GetTickCount64();
   g_closeNext = (g_closeNext + 1) % CLOSE_BUF;
  }

bool ClosePosition(const ulong ticket, const string reason)
  {
   if(!g_isTester && CloseRequestedRecently(ticket))
      return false;
   RememberClose(ticket, reason);
   bool ok = g_trade.PositionClose(ticket);
   uint rc = g_trade.ResultRetcode();
   if(ok && RetcodeDone(rc))
      return true;
   if(!PositionSelectByTicket(ticket))
      return true;                     // already gone, e.g. the broker-side stop got there first
   SetError(StringFormat("close %I64u failed: %u %s", ticket, rc, g_trade.ResultRetcodeDescription()));
   return false;
  }

void CloseAll(const string reason)
  {
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic)
         continue;
      ClosePosition(ticket, reason);
     }
  }

//+------------------------------------------------------------------+
//| Opening positions                                                |
//+------------------------------------------------------------------+
double StopDistance(const double spread)
  {
   long   stopsLevel = SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL);
   double minDist    = (double)stopsLevel * _Point + spread + _Point;
   return MathMax(g_p.stop_loss, minDist);
  }

//--- a position without a server-side stop gets one (the in-code stop still applies)
void AttachStop(const ulong ticket, const int dir, const double openPrice, const MqlTick &tick)
  {
   ulong now = GetTickCount64();
   if(!g_isTester && now - g_lastStopTryMs < 2000)
      return;
   g_lastStopTryMs = now;
   double dist = StopDistance(tick.ask - tick.bid);
   double sl   = NormalizeDouble((dir > 0) ? openPrice - dist : openPrice + dist, _Digits);
   if(!g_trade.PositionModify(ticket, sl, 0.0))
      SetError(StringFormat("set stop on %I64u failed: %u %s", ticket,
                                 g_trade.ResultRetcode(), g_trade.ResultRetcodeDescription()));
  }

bool OpenPosition(const int dir, const MqlTick &tick)
  {
   double price = (dir > 0) ? tick.ask : tick.bid;
   double dist  = StopDistance(tick.ask - tick.bid);
   double sl    = NormalizeDouble((dir > 0) ? price - dist : price + dist, _Digits);
   bool   ok    = (dir > 0) ? g_trade.Buy(g_p.lots, _Symbol, 0.0, sl, 0.0, "xs")
                            : g_trade.Sell(g_p.lots, _Symbol, 0.0, sl, 0.0, "xs");
   uint   rc    = g_trade.ResultRetcode();
   if(!(ok && RetcodeDone(rc)) && rc == TRADE_RETCODE_INVALID_STOPS)
     {
      // Some execution modes refuse a stop on the opening order: open bare,
      // AttachStop adds it on the next tick.
      ok = (dir > 0) ? g_trade.Buy(g_p.lots, _Symbol, 0.0, 0.0, 0.0, "xs")
                     : g_trade.Sell(g_p.lots, _Symbol, 0.0, 0.0, 0.0, "xs");
      rc = g_trade.ResultRetcode();
     }
   g_lastEntryMsc = tick.time_msc;
   if(ok && RetcodeDone(rc))
     {
      double filled = g_trade.ResultPrice();
      g_lastEntryPrice = (filled > 0.0) ? filled : price;
      g_dayTrades++;
      return true;
     }
   SetError(StringFormat("open failed: %u %s", rc, g_trade.ResultRetcodeDescription()));
   g_blockUntilMsc = tick.time_msc + 2000;
   return false;
  }

//+------------------------------------------------------------------+
//| Today's realized result and entry count, from account history    |
//+------------------------------------------------------------------+
void RecalcDay()
  {
   datetime now      = TimeCurrent();
   datetime dayStart = (datetime)((long)now - ((long)now % 86400));
   if(!HistorySelect(dayStart, now + 86400))
     {
      g_recalc = true;                 // keep the old totals and try again
      return;
     }
   g_dayRealized = 0.0;
   g_dayTrades   = 0;
   int  total = HistoryDealsTotal();
   long ours[];
   int  nOurs = 0;
   ArrayResize(ours, 0, 256);
   for(int i = 0; i < total; i++)
     {
      ulong deal = HistoryDealGetTicket(i);
      if(deal == 0)
         continue;
      if(HistoryDealGetString(deal, DEAL_SYMBOL) != _Symbol)
         continue;
      if(HistoryDealGetInteger(deal, DEAL_ENTRY) != DEAL_ENTRY_IN)
         continue;
      if(HistoryDealGetInteger(deal, DEAL_MAGIC) != InpMagic)
         continue;
      ArrayResize(ours, nOurs + 1, 256);
      ours[nOurs] = HistoryDealGetInteger(deal, DEAL_POSITION_ID);
      nOurs++;
      g_dayTrades++;
      g_dayRealized += HistoryDealGetDouble(deal, DEAL_COMMISSION) + HistoryDealGetDouble(deal, DEAL_FEE);
     }
   for(int i = 0; i < total; i++)
     {
      ulong deal = HistoryDealGetTicket(i);
      if(deal == 0)
         continue;
      if(HistoryDealGetString(deal, DEAL_SYMBOL) != _Symbol)
         continue;
      long entry = HistoryDealGetInteger(deal, DEAL_ENTRY);
      if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY)
         continue;
      bool mine = (HistoryDealGetInteger(deal, DEAL_MAGIC) == InpMagic);
      if(!mine)
        {
         long pos = HistoryDealGetInteger(deal, DEAL_POSITION_ID);
         for(int k = 0; k < nOurs; k++)
            if(ours[k] == pos)
              {
               mine = true;
               break;
              }
        }
      if(!mine)
         continue;
      g_dayRealized += HistoryDealGetDouble(deal, DEAL_PROFIT) + HistoryDealGetDouble(deal, DEAL_SWAP)
                       + HistoryDealGetDouble(deal, DEAL_COMMISSION) + HistoryDealGetDouble(deal, DEAL_FEE);
     }
  }

//+------------------------------------------------------------------+
//| Expert initialization                                            |
//+------------------------------------------------------------------+
int OnInit()
  {
   g_isTester = (bool)MQLInfoInteger(MQL_TESTER);
   string sym = _Symbol;
   StringToUpper(sym);
   if(StringFind(sym, "XAU") < 0 && StringFind(sym, "GOLD") < 0)
     {
      Alert("XauScalper: attach this to the XAUUSD chart. Its distances are dollars of gold price.");
      return INIT_FAILED;
     }
   if(InpLots <= 0.0 || InpMaxPositions < 1 || InpTakeProfit <= 0.0 || InpStopLoss <= 0.0 || InpTrigger <= 0.0)
     {
      Alert("XauScalper: lot size, max positions, take profit, stop loss and trigger must be above zero.");
      return INIT_PARAMETERS_INCORRECT;
     }
   g_hedging = (AccountInfoInteger(ACCOUNT_MARGIN_MODE) == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING);
   if(!g_hedging)
      Print("XauScalper: this is not a hedging account, so only one position is used at a time.");

   g_trade.SetExpertMagicNumber((ulong)InpMagic);
   g_trade.SetDeviationInPoints((ulong)InpSlippagePoints);
   g_trade.SetTypeFillingBySymbol(_Symbol);
   g_trade.SetAsyncMode(false);
   g_trade.LogLevel(LOG_LEVEL_ERRORS);

   for(int i = 0; i < CLOSE_BUF; i++)
     {
      g_closeTicket[i] = 0;
      g_closeReason[i] = "";
      g_closeAtMs[i]   = 0;
     }

   ParamsFromInputs(g_base);
   if(!g_isTester)
      FolderCreate(InpFolder);
   LoadParams();
   g_recalc = false;
   RecalcDay();

   PrintFormat("XauScalper started on %s: contract %.0f oz, point %.3f, digits %d, stops level %d points, lot %.2f, hedging %s",
               _Symbol, SymbolInfoDouble(_Symbol, SYMBOL_TRADE_CONTRACT_SIZE), _Point, _Digits,
               (int)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL), g_p.lots,
               g_hedging ? "yes" : "no");
   if(!g_isTester)
     {
      EventSetTimer(5);
      WriteStatus();
     }
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   Comment("");
  }

void OnTimer()
  {
   g_recalc = true;                    // rebuild today's totals at least every 5 seconds
   LoadParams();
   WriteStatus();
   ShowComment();
  }

//+------------------------------------------------------------------+
//| Main loop                                                        |
//+------------------------------------------------------------------+
void OnTick()
  {
   MqlTick tick;
   if(!SymbolInfoTick(_Symbol, tick))
      return;
   if(tick.bid <= 0.0 || tick.ask <= 0.0)
      return;
   double mid    = (tick.bid + tick.ask) / 2.0;
   long   nowMsc = tick.time_msc;
   PushTick(nowMsc, mid);
   g_lastSpread = tick.ask - tick.bid;

   long day = (long)tick.time / 86400;
   if(day != g_day)
     {
      g_day = day;
      if(!g_haltedForGood)
        {
         g_halted = false;
         g_haltReason = "";
        }
      g_recalc = true;
     }
   if(g_recalc)
     {
      g_recalc = false;
      RecalcDay();
     }

   //--- manage open positions
   int    count    = 0;
   int    side     = 0;
   bool   mixed    = false;
   double floating = 0.0;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0)
         continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic)
         continue;
      int    dir       = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? 1 : -1;
      double openPrice = PositionGetDouble(POSITION_PRICE_OPEN);
      long   openMsc   = PositionGetInteger(POSITION_TIME_MSC);
      double sl        = PositionGetDouble(POSITION_SL);
      double profit    = PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
      double exitPrice = (dir > 0) ? tick.bid : tick.ask;
      double move      = (exitPrice - openPrice) * dir;

      if(openMsc > g_lastEntryMsc)
        {
         g_lastEntryMsc   = openMsc;
         g_lastEntryPrice = openPrice;
        }

      // The broker-side stop normally gets there first; this one covers a
      // position whose stop is missing or wider than the current setting.
      string reason = "";
      if(move <= -g_p.stop_loss)
         reason = "sl";
      else if(move >= g_p.take_profit)
         reason = "tp";
      else if(g_p.max_hold_s > 0.0 && nowMsc - openMsc >= (long)(g_p.max_hold_s * 1000.0))
         reason = "time";
      if(reason != "")
        {
         if(ClosePosition(ticket, reason))
           {
            if(profit < 0.0)
               g_lastLossMsc = nowMsc;   // OnTradeTransaction confirms it after this tick
            continue;
           }
        }
      else if(sl == 0.0)
         AttachStop(ticket, dir, openPrice, tick);

      count++;
      floating += profit;
      if(side == 0)
         side = dir;
      else if(side != dir)
         mixed = true;
     }
   g_openCount = count;
   g_floating  = floating;
   if(g_isTester)
      ShowComment();                   // no timer in the tester; only draws in visual mode

   //--- account-level stops
   if(!g_halted && g_p.daily_loss_limit > 0.0 && g_dayRealized + floating <= -g_p.daily_loss_limit)
     {
      g_halted = true;
      g_haltReason = "daily loss limit reached";
      Print("XauScalper: daily loss limit reached, closing everything until tomorrow.");
     }
   if(!g_haltedForGood && InpMinEquity > 0.0 && AccountInfoDouble(ACCOUNT_EQUITY) < InpMinEquity)
     {
      g_halted = true;
      g_haltedForGood = true;
      g_haltReason = "equity below the minimum";
      Print("XauScalper: equity is below the minimum, closing everything and stopping.");
     }
   if(count > 0 && (g_halted || g_p.close_all))
     {
      CloseAll(g_halted ? "daily_stop" : "manual");
      return;
     }

   //--- entries
   if(g_halted || !g_p.enabled || g_p.close_all)
      return;
   if(g_dayTrades >= g_p.max_trades_per_day)
      return;
   if(g_lastSpread > g_p.max_spread + 1e-9)
      return;
   if(!InSession(tick.time))
      return;
   int    ticksInWindow = 0;
   double burst = Burst(nowMsc, mid, ticksInWindow);
   g_lastMomentum = burst;
   if(ticksInWindow < g_p.min_ticks)
      return;
   if(MathAbs(burst) < g_p.trigger)
      return;
   int dir = (burst > 0.0) ? 1 : -1;
   if(g_p.mode == (int)SCALP_FADE)
      dir = -dir;
   if(count >= g_p.max_positions)
      return;
   if(count > 0 && (mixed || side != dir))
      return;
   if(nowMsc < g_blockUntilMsc)
      return;
   if(nowMsc - g_lastEntryMsc < (long)(g_p.min_entry_gap_s * 1000.0))
      return;
   if(g_lastLossMsc > 0 && nowMsc - g_lastLossMsc < (long)(g_p.cooldown_loss_s * 1000.0))
      return;
   double price = (dir > 0) ? tick.ask : tick.bid;
   if(count > 0 && MathAbs(price - g_lastEntryPrice) < g_p.add_spacing - 1e-9)
      return;
   if(!TradingAllowed())
      return;
   OpenPosition(dir, tick);
  }

//+------------------------------------------------------------------+
//| Log every closed trade and refresh today's totals                |
//+------------------------------------------------------------------+
void OnTradeTransaction(const MqlTradeTransaction &trans,
                        const MqlTradeRequest &request,
                        const MqlTradeResult &result)
  {
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD)
      return;
   if(trans.symbol != _Symbol)
      return;
   g_recalc = true;
   ulong deal = trans.deal;
   if(deal == 0 || !HistoryDealSelect(deal))
      return;
   long entry = HistoryDealGetInteger(deal, DEAL_ENTRY);
   if(entry != DEAL_ENTRY_OUT && entry != DEAL_ENTRY_OUT_BY)
      return;

   long   posId      = HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   long   dealType   = HistoryDealGetInteger(deal, DEAL_TYPE);
   long   reasonCode = HistoryDealGetInteger(deal, DEAL_REASON);
   long   exitMsc    = HistoryDealGetInteger(deal, DEAL_TIME_MSC);
   double exitPrice  = HistoryDealGetDouble(deal, DEAL_PRICE);
   double volume     = HistoryDealGetDouble(deal, DEAL_VOLUME);
   double net        = HistoryDealGetDouble(deal, DEAL_PROFIT) + HistoryDealGetDouble(deal, DEAL_SWAP)
                       + HistoryDealGetDouble(deal, DEAL_COMMISSION) + HistoryDealGetDouble(deal, DEAL_FEE);

   //--- find the opening leg: it carries the magic number, entry price and time
   if(!HistorySelectByPosition(posId))
      return;
   bool   mine       = false;
   double entryPrice = 0.0;
   long   entryMsc   = 0;
   int    total      = HistoryDealsTotal();
   for(int i = 0; i < total; i++)
     {
      ulong d = HistoryDealGetTicket(i);
      if(d == 0)
         continue;
      if(HistoryDealGetInteger(d, DEAL_ENTRY) != DEAL_ENTRY_IN)
         continue;
      if(HistoryDealGetInteger(d, DEAL_MAGIC) != InpMagic)
         continue;
      mine       = true;
      entryPrice = HistoryDealGetDouble(d, DEAL_PRICE);
      entryMsc   = HistoryDealGetInteger(d, DEAL_TIME_MSC);
      net       += HistoryDealGetDouble(d, DEAL_COMMISSION) + HistoryDealGetDouble(d, DEAL_FEE);
      break;
     }
   if(!mine)
      return;
   if(net < 0.0)
      g_lastLossMsc = exitMsc;
   if(g_isTester)
      return;

   string reason = CloseReasonFor((ulong)posId);
   if(reasonCode == DEAL_REASON_SL)
      reason = "sl";
   else if(reasonCode == DEAL_REASON_SO)
      reason = "stop_out";
   else if(reason == "")
      reason = "manual";

   string name = FilePath("trades.csv");
   if(!FileIsExist(name))
      AppendLine(name, "close_time,position,direction,lots,entry,exit,net,reason,hold_s,balance");
   string line = TimeToString((datetime)(exitMsc / 1000), TIME_DATE | TIME_SECONDS) + ","
                 + IntegerToString(posId) + ","
                 + ((dealType == DEAL_TYPE_SELL) ? "buy" : "sell") + ","
                 + DoubleToString(volume, 2) + ","
                 + DoubleToString(entryPrice, _Digits) + ","
                 + DoubleToString(exitPrice, _Digits) + ","
                 + DoubleToString(net, 2) + ","
                 + reason + ","
                 + DoubleToString((double)(exitMsc - entryMsc) / 1000.0, 1) + ","
                 + DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2);
   AppendLine(name, line);
  }
//+------------------------------------------------------------------+
