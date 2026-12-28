# CHANAKYA BOT
NIFTY ATM option **paper** trading on live Upstox bid/ask. No order code; the Analytics Token is read-only.

## Rules (edit in config.py)
| Item | Value |
|---|---|
| Window | starts 15:00, signal 15:22, no entry after 15:24, time exit 15:38, EOD 15:40 IST |
| Signal | NIFTY futures 1-min candles: 50% (15:00-15:22 move + VWAP), 50% (15:17-15:22 move) |
| Trade | score >= +15 buy ATM CE, <= -15 buy ATM PE, else none; max 1 a day |
| Price feed | Upstox V3 WebSocket, 5 levels; REST snapshot if silent 3 s |
| Fill | buy from lowest ask up, sell from highest bid down, across levels if needed, 500 ms after the trigger (ORDER_DELAY_MS) |
| Stop-loss | -15% of premium on every trade |
| Total loss limit | Rs 3,000 net across all trades. The last trade's SL is tightened to fit, then trading stops (TOTAL_LOSS_LIMIT) |
| Profit lock | at MTM +Rs 1,100 the SL moves to +Rs 1,100 |
| Target | +20% of premium (TARGET_PCT, None to remove) |
| Journal | peak MTM, peak time, worst MTM, lock flag per trade |
| Size | 1 lot (lot size read from Upstox), capital Rs 1,00,000 |
| Expiry | nearest weekly; on expiry day, next week's ATM |

These values are untested starting points, not a proven edge.

## Setup on GitHub
1. Create a **private** repo and upload the contents of this folder, including `.github`.
   If the web upload misses `.github`, use Add file > Create new file and type
   `.github/workflows/chanakya.yml`, then paste the contents.
2. Upstox > Developer Apps > Analytics > Generate Token (valid 1 year).
3. Telegram: create a bot with @BotFather, send it any message, get your chat id from
   `https://api.telegram.org/bot<TOKEN>/getUpdates`.
4. Repo Settings > Secrets and variables > Actions, add:
   `UPSTOX_ANALYTICS_TOKEN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`.
5. Actions > CHANAKYA BOT > Run workflow > **check** (do this during market hours, after 09:30).
   You should get "CHECK OK" and "WebSocket OK" with bid/ask levels on Telegram.

It then runs by itself on trading days. Holidays are skipped.
The CSV is sent after the last session of each week. Manual: Run workflow > report.

## Laptop (Windows)
Install Python 3.10+, copy `.env.example` to `.env`, fill it in. Then:
`run_laptop.bat --check`, and `run_laptop.bat` before 15:00 on trading days.
Disable the GitHub workflow first and copy `data/journal.csv` over, or you get two journals.

## Know the limits
- GitHub schedules can be late or dropped. Late past 15:24 = logged "no trade".
  For punctual runs, trigger the workflow from an external scheduler or use the laptop.
- A private repo has limited free Actions minutes (about 90 are used per trading day); check Billing.
- Paper fills from real quotes. Real orders can differ (queue position, latency, rejections).
  The stream sends depth snapshots, not every exchange order event.
- Charges are estimates. The CSV opens in Excel.
