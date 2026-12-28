"""CHANAKYA BOT settings. All rules live here. PAPER TRADING ONLY."""
BOT_NAME = "CHANAKYA BOT"

# Timings (IST, HH:MM)
START = "15:00"
SIGNAL = "15:22"
LAST_ENTRY = "15:24"      # later than this = no trade (e.g. GitHub started late)
TIME_EXIT = "15:38"
EOD = "15:40"

# Signal
THRESHOLD = 15.0          # composite >= +15 buy CE, <= -15 buy PE

# Money and risk
CAPITAL = 100000.0
LOTS = 1                  # fixed, one trade a day
SL_PCT = 15.0             # stop-loss on premium, every trade
TOTAL_LOSS_LIMIT = 3000.0 # cumulative net loss across all trades; None = off
LOCK_MTM = 1100.0         # once MTM reaches this, SL moves up to lock it
TARGET_PCT = 20.0         # target on premium; None = no target, run to time exit
STUDY_SESSIONS = 30       # send the CSV at this session count
MAX_SPREAD_PCT = 2.0
SKIP_EXPIRY_DAY_CONTRACT = True   # expiry day: buy next week's ATM
STALE_SECONDS = 3         # WebSocket silent this long = use a REST snapshot
ORDER_DELAY_MS = 500      # fill from the book this long after the trigger; 0 = instant

# Estimated charges; verify against your Upstox contract note
BROKERAGE_PER_ORDER = 20.0
STT_SELL_PCT = 0.15
EXCHANGE_TXN_PCT = 0.03553
SEBI_PCT = 0.0001
STAMP_BUY_PCT = 0.003
GST_PCT = 18.0
