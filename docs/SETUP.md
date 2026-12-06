# Setup guide: Windows server, HFM MetaTrader 5, Hermes

Work through the stages in order. Do not put real money in before stage 4 says to.

## Stage 1: Server and MetaTrader

1. Rent a Windows server (2 CPU cores and 4 GB of memory is enough; Windows Server
   2019 or 2022). Pick a location near HFM's trade servers. After MetaTrader is
   installed, the bottom-right corner of its window shows the connection delay in
   milliseconds: under 20 ms is good, over 100 ms is a reason to try another location.
2. Connect to the server with Remote Desktop.
3. In your HFM client area, open a **demo** MT5 account of the same type you plan to
   trade live (Zero or Premium). Download HFM's MetaTrader 5 from the client area and
   install it on the server. Log in to the demo account.
4. In MetaTrader, open the **Market Watch** panel, right-click, choose **Symbols**, and
   make sure **XAUUSD** is shown. Open a chart for it.

## Stage 2: Install the bot

1. Download `mt5/XauScalper.mq5` from this repository to the server.
2. In MetaTrader choose **File > Open Data Folder**, then open `MQL5\Experts` and copy
   the file there.
3. Press **F4** to open MetaEditor. Open `XauScalper.mq5` from the Navigator and press
   **F7** to compile. The bottom panel should end with `0 errors`.
   The file has not been compiled by its author (the compiler only runs on Windows), so
   if errors appear, copy the text of the panel and send it back for a fix.
4. Back in MetaTrader: **Tools > Options > Expert Advisors**, tick
   **Allow algorithmic trading**.
5. Compare the time shown in Market Watch with UTC time. The difference in hours is the
   **Server time minus UTC** input (commonly 2 in winter, 3 in summer). It is only used
   by the Strategy Tester; when running live the bot measures the difference itself.

## Stage 3: Test on HFM's own price history

This is the most important test, because it uses HFM's real recorded spreads.

1. Press **Ctrl+R** to open the Strategy Tester.
2. Expert: `XauScalper`. Symbol: `XAUUSD`. Modelling: **Every tick based on real ticks**.
   Date: the last one to three months. Deposit: 1000. Leverage: the same as your account.
3. Press **Start**. When it finishes, read the **Backtest** tab:
   - **Total Net Profit** and **Profit Factor** (above 1.0 means it made money)
   - **Total Trades** (a few hundred at least before the numbers mean anything)
   - **Balance Drawdown Maximal**
4. Run it again with **Mode = Fade** in the Inputs tab, and compare.
5. On a Zero account the tester may not apply the per-lot commission. In the tester
   settings, set a custom commission equal to what HFM charges you, or subtract it by
   hand: commission per lot x 0.01 x number of trades.

If the result is negative here, it will be negative live. Do not go further with those
settings; change them and test again, or send the report back for analysis.

## Stage 4: Run on the demo account

1. Drag **XauScalper** from the Navigator onto the XAUUSD chart. Keep the default inputs
   unless stage 3 gave you better ones. Press OK.
2. Click the **Algo Trading** button in the toolbar so it turns green. The chart's
   top-left corner shows the bot's state.
3. Leave it running for at least two weeks and several hundred trades.
4. Every closed trade is logged to `MQL5\Files\XauScalper\trades.csv` in the data folder.

Go live only if the demo result is positive after costs over those weeks, and start with
the smallest lot. Demo fills are better than live fills, so expect live to be a little
worse.

### What the safety inputs do

| Input | Default | Effect |
|---|---|---|
| Lot size | 0.01 | Size of each position. 0.01 lot is 1 ounce: a $1 move is $1. |
| Max stacked positions | 3 | Positions open at once, all in one direction. |
| Stop loss | 0.60 | Each position is closed at a 60-cent adverse move. Also placed with the broker, so it holds if the server goes offline. |
| Max spread | 0.35 | No new trades while the spread is wider than this. |
| Daily loss limit | 10.00 | When today's loss reaches this, everything is closed and the bot stops until the next day. |
| Max entries per day | 300 | Hard cap on trades per day. |
| Stop below equity | 0 (off) | Set this to, for example, 80% of your deposit to stop the bot for good if the account falls that far. |

The **Algo Trading** button is the master switch: turning it off stops the bot at once.
Open positions keep their broker-side stop loss.

## Stage 5: Hermes supervisor (optional, after the bot runs)

Hermes does not place trades. It watches the bot, sends you reports and alerts, and can
adjust settings inside the limits above. It needs a paid AI model subscription or API key.

1. On the server, open PowerShell and install Hermes:

   ```powershell
   iex (irm https://hermes-agent.nousresearch.com/install.ps1)
   ```

2. Run `hermes setup` and choose a model provider.
3. Create a Telegram bot: message **@BotFather** on Telegram, send `/newbot`, and keep the
   token it gives you. Message **@userinfobot** to get your numeric user ID.
4. Run `hermes gateway setup`, choose Telegram, and enter the token and your user ID.
   Then run `hermes gateway start`.
5. Copy the skill and the watchdog into Hermes' folders:

   ```powershell
   $h = "$env:LOCALAPPDATA\hermes"
   Copy-Item -Recurse hermes\skills\trading "$h\skills\" -Force
   New-Item -ItemType Directory -Force "$h\scripts" | Out-Null
   Copy-Item hermes\scripts\xau_watchdog.py "$h\scripts\"
   Copy-Item hermes\skills\trading\xau-scalper\scripts\xau_supervisor.py "$h\scripts\"
   ```

6. Schedule the jobs:

   ```powershell
   hermes cron create "every 5m" --no-agent --script xau_watchdog.py --deliver telegram --name "xau-watchdog"
   hermes cron create "30 21 * * 1-5" "Run the daily review from the xau-scalper skill and send me the result." --skill xau-scalper --deliver telegram --name "xau-daily-review"
   hermes cron create "0 10 * * 6" "Run the weekly tuning from the xau-scalper skill. Follow its hard rules." --skill xau-scalper --deliver telegram --name "xau-weekly-tuning"
   ```

   The watchdog uses no AI model: it only messages you when the bot stops, halts on its
   loss limit, or reports an error.
7. From Telegram you can now ask things like "how is the gold bot doing?" or "stop the
   gold bot".

If the supervisor script cannot find the bot's folder, set the environment variable
`XAU_SCALPER_DIR` to `<data folder>\MQL5\Files\XauScalper`.
