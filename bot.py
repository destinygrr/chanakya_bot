"""CHANAKYA BOT: NIFTY ATM option PAPER trading. It cannot place orders."""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import config as C
import strategy as S
from feed import DepthFeed
from journal import Journal
from notify import Telegram
from upstox import NIFTY, Upstox

IST = timezone(timedelta(hours=5, minutes=30))
HERE = os.path.dirname(os.path.abspath(__file__))


def load_env():
    path = os.path.join(HERE, ".env")
    if os.path.exists(path):
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                if "=" in line and not line.startswith("#"):
                    k, v = line.strip().split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"'))


class Clock:
    def now(self):
        return datetime.now(IST)

    def sleep(self, seconds):
        time.sleep(seconds)


class Bot:
    def __init__(self, api, tg, journal, clock, state_path, feed):
        self.api, self.tg, self.journal, self.clock, self.state = api, tg, journal, clock, state_path
        self.feed, self.warned = feed, False

    def at(self, hhmm):
        h, m = map(int, hhmm.split(":"))
        return self.clock.now().replace(hour=h, minute=m, second=0, microsecond=0)

    def wait(self, hhmm):
        while (left := (self.at(hhmm) - self.clock.now()).total_seconds()) > 0:
            self.clock.sleep(min(left, 30))

    def hms(self):
        return self.clock.now().strftime("%H:%M:%S")

    def run(self):
        today = self.clock.now().date()
        if today.weekday() >= 5 or self.api.is_holiday(today):
            print("Market closed today.")
            return
        if self.journal.has(today):
            print("Today is already journaled. Nothing to do.")
            return
        pos = self.load_position(today)
        if pos:
            self.feed.start()
            self.feed.subscribe(pos["key"])
            self.tg.send(f"Resuming open paper position {pos['symbol']}")
        else:
            if self.clock.now() >= self.at(C.LAST_ENTRY):
                self.finish(today, {"status": "NO_TRADE", "reason": "Bot started after entry window"})
                return
            self.wait(C.START)
            self.feed.start()
            if C.TOTAL_LOSS_LIMIT and self.journal.total_pnl() <= -C.TOTAL_LOSS_LIMIT:
                self.finish(today, {"status": "NO_TRADE",
                                    "reason": f"Total loss limit ₹{C.TOTAL_LOSS_LIMIT:,.0f} reached"})
                return
            self.tg.send(f"Started {self.hms()}. Signal at {C.SIGNAL}, all exits by {C.TIME_EXIT}.")
            fut = self.api.futures_key(today)
            contracts = self.api.contracts()
            pos = self.enter(today, fut, contracts)
        if pos:
            self.finish(today, self.monitor(pos))
        else:
            return

    def skip(self, today, reason, sig=None):
        sig = sig or {}
        self.finish(today, {"status": "NO_TRADE", "reason": reason, "score": sig.get("score", ""),
                            "cpm": sig.get("cpm", ""), "battle": sig.get("battle", "")})

    def book(self, key):
        """Freshest depth: WebSocket, or a REST snapshot if the stream is silent."""
        b = self.feed.latest(C.STALE_SECONDS)
        if b:
            return b
        if not self.warned:
            self.warned = True
            self.tg.send_later("WARNING: WebSocket silent, using REST snapshots.")
        return self.api.quote(key)

    def fill_price(self, key, qty, side):
        """Price after the simulated order delay."""
        self.clock.sleep(C.ORDER_DELAY_MS / 1000)
        book = self.book(key)
        levels = book["asks" if side == "buy" else "bids"]
        price = S.fill(levels, qty, side)
        if price is None:
            raise ValueError("Not enough quantity in 5 levels")
        return price, book["source"], S.depth_text(levels, side)

    def enter(self, today, fut, contracts):
        self.wait(C.SIGNAL)
        self.clock.sleep(3)  # let the 15:21 candle publish
        sig = None
        while self.clock.now() < self.at(C.LAST_ENTRY):
            try:
                candles = self.api.candles(fut)
                if not any(c[0][11:16] == "15:21" for c in candles):
                    raise ValueError("15:21 candle not ready")
                sig = S.signal(candles)
                if not sig["side"]:
                    return self.skip(today, "FLAT signal", sig)
                spot = self.api.quote(NIFTY)["ltp"]
                con = S.pick_contract(contracts, spot, sig["side"], today)
                key, qty = con["instrument_key"], C.LOTS * int(con["lot_size"])
                self.feed.subscribe(key)
                first = self.feed.next(C.STALE_SECONDS) or self.book(key)
                if not first["bids"] or not first["asks"]:
                    raise ValueError("No valid bid/ask")
                best_bid = max(p for p, _ in first["bids"])
                best_ask = min(p for p, _ in first["asks"])
                spread = (best_ask - best_bid) / best_ask * 100
                if not 0 <= spread <= C.MAX_SPREAD_PCT:
                    raise ValueError(f"Spread {spread:.2f}% not acceptable")
                entry, source, depth = self.fill_price(key, qty, "buy")
                bid_now = S.fill(self.book(key)["bids"], qty, "sell") or best_bid
                break
            except Exception as e:
                print(f"Entry retry: {e}")
                self.clock.sleep(1)
        else:
            return self.skip(today, "No usable data/quote in entry window", sig)

        lots = C.LOTS
        if entry * qty > self.journal.equity():
            return self.skip(today, f"Premium ₹{entry} exceeds available capital", sig)
        sl = S.price_at(entry, -entry * qty * C.SL_PCT / 100, qty)
        capped = "NO"
        if C.TOTAL_LOSS_LIMIT:
            room = C.TOTAL_LOSS_LIMIT + self.journal.total_pnl()
            floor = S.price_at(entry, -(room - S.charges(entry, sl, qty)), qty)
            if floor > sl:
                sl, capped = floor, "YES"
            if sl >= bid_now:
                return self.skip(today, f"Total loss limit: only ₹{room:,.0f} left", sig)
        pos = {"date": today.isoformat(), "key": con["instrument_key"],
               "symbol": con["trading_symbol"], "strike": con["strike_price"], "type": sig["side"],
               "expiry": con["expiry"], "lots": lots, "qty": qty, "entry_time": self.hms(),
               "entry_ask": entry, "sl": sl, "locked": "NO", "capped": capped,
               "target": round(entry * (1 + C.TARGET_PCT / 100), 2) if C.TARGET_PCT else "",
               "score": sig["score"], "cpm": sig["cpm"], "battle": sig["battle"],
               "high": bid_now, "low": bid_now, "peak_time": self.hms(),
               "entry_source": source, "entry_depth": depth}
        self.save_position(pos)
        self.tg.send(f"ENTRY {pos['entry_time']}\nBUY {pos['symbol']}\nAsk ₹{entry} x {pos['qty']} "
                     f"({lots} lot)\nSL ₹{pos['sl']} ({'total loss limit' if capped == 'YES' else f'-{C.SL_PCT:.0f}%'}) | Target ₹{pos['target'] or 'none'}\n"
                     f"Profit lock at MTM +₹{C.LOCK_MTM:,.0f}\n"
                     f"Score {sig['score']} | NIFTY {spot}\n"
                     f"Fill: {source} | asks {depth}")
        return pos

    def monitor(self, pos):
        key, qty, last = pos["key"], pos["qty"], None
        while True:
            try:
                book = self.feed.next(C.STALE_SECONDS) or self.book(key)  # every update, in order
                bid = S.fill(book["bids"], qty, "sell")
                if bid is None:
                    raise ValueError("not enough bid quantity")
                now = self.clock.now()
                last = (bid, book["source"], S.depth_text(book["bids"], "sell"))
                changed = bid > pos["high"] or bid < pos["low"]
                if bid > pos["high"]:
                    pos["high"], pos["peak_time"] = bid, self.hms()
                pos["low"] = min(pos["low"], bid)
                stop = ("PROFIT-LOCK SL HIT" if pos["locked"] == "YES"
                        else "TOTAL LOSS LIMIT SL HIT" if pos.get("capped") == "YES" else "SL HIT")
                reason = (stop if bid <= pos["sl"]
                          else "TARGET" if pos["target"] and bid >= pos["target"]
                          else "TIME EXIT" if now >= self.at(C.TIME_EXIT) else None)
                if reason:
                    return self.close(pos, self.fill_price(key, qty, "sell"), reason)
                lock = S.price_at(pos["entry_ask"], C.LOCK_MTM, qty)
                if pos["locked"] == "NO" and bid >= lock:
                    pos["sl"], pos["locked"], changed = lock, "YES", True
                    self.tg.send_later(f"PROFIT LOCK ON {self.hms()}\n{pos['symbol']} bid ₹{bid}\n"
                                       f"SL moved to ₹{lock} (MTM +₹{C.LOCK_MTM:,.0f})")
                if changed:
                    self.save_position(pos)  # survives a restart
            except Exception as e:
                print(f"Price error: {e}")
                self.clock.sleep(0.5)
            if self.clock.now() >= self.at(C.EOD):
                fallback = last or (pos["sl"], "NONE", "")  # never invent a better price
                return self.close(pos, fallback, "DATA FAILURE (unreliable exit)")

    def close(self, pos, exit_fill, reason):
        bid, source, depth = exit_fill
        entry, qty = pos["entry_ask"], pos["qty"]
        gross = round((bid - entry) * qty, 2)
        cost = S.charges(entry, bid, qty)
        row = dict(pos, status="TRADE", exit_source=source, exit_depth=depth, exit_time=self.hms(), exit_bid=bid, exit_reason=reason,
                   gross_pnl=gross, charges=cost, net_pnl=round(gross - cost, 2),
                   result="WIN" if gross > cost else "LOSS",
                   peak_mtm=round((pos["high"] - entry) * qty, 2),
                   worst_mtm=round((pos["low"] - entry) * qty, 2),
                   mfe_pct=round((pos["high"] / entry - 1) * 100, 2),
                   mae_pct=round((pos["low"] / entry - 1) * 100, 2))
        title = f"🛑 {reason}" if "SL HIT" in reason else f"EXIT ({reason})"
        self.tg.send(f"{title} {row['exit_time']}\n{pos['symbol']} bid ₹{bid}\n"
                     f"PEAK MTM ₹{row['peak_mtm']:,.2f} at {row['peak_time']}\n"
                     f"Worst MTM ₹{row['worst_mtm']:,.2f}\n"
                     f"Fill: {source} | bids {depth}\n"
                     f"Gross ₹{gross:,.2f} | Charges ₹{cost:,.2f}\nNET ₹{row['net_pnl']:,.2f}")
        return row

    def finish(self, today, row):
        row = self.journal.add(dict(row, date=today.isoformat()))
        if os.path.exists(self.state):
            os.remove(self.state)
        self.feed.stop()
        self.wait(C.EOD)
        head = (f"{row['symbol']}: net ₹{float(row['net_pnl']):,.2f} ({row['exit_reason']})\nPeak MTM ₹{float(row['peak_mtm']):,.2f}"
                if row["status"] == "TRADE" else f"No trade: {row['reason']}")
        self.tg.send(f"EOD {today:%d-%b-%Y}\n{head}\n\n{self.journal.summary(since=today)}")
        if self.last_session_of_week(today):
            self.weekly(today)
        elif len(self.journal.rows()) == C.STUDY_SESSIONS:
            self.tg.send_file(self.journal.path, f"{C.BOT_NAME} {C.STUDY_SESSIONS}-session journal")

    def last_session_of_week(self, today):
        try:
            later = [today + timedelta(d) for d in range(1, 5 - today.weekday())]
            return all(self.api.is_holiday(d) for d in later)
        except Exception:
            return today.weekday() == 4

    def weekly(self, today):
        if not os.path.exists(self.journal.path):
            self.tg.send("No journal yet.")
            return
        monday = today - timedelta(today.weekday())
        self.tg.send(f"WEEKLY REPORT (from {monday:%d-%b})\n{self.journal.summary(since=monday)}")
        self.tg.send_file(self.journal.path, f"{C.BOT_NAME} journal up to {today}")

    def save_position(self, pos):
        os.makedirs(os.path.dirname(self.state), exist_ok=True)
        with open(self.state, "w") as f:
            json.dump(pos, f)

    def load_position(self, today):
        if os.path.exists(self.state):
            with open(self.state) as f:
                pos = json.load(f)
            if pos.get("date") == today.isoformat():
                return pos
        return None


def main():
    ap = argparse.ArgumentParser(description=C.BOT_NAME)
    ap.add_argument("--check", action="store_true", help="test credentials and data, no trade")
    ap.add_argument("--report", action="store_true", help="send weekly report and CSV now")
    args = ap.parse_args()
    load_env()
    env = os.environ.get
    tg = Telegram(env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID"))
    try:
        api = Upstox(env("UPSTOX_ANALYTICS_TOKEN"))
        clock = Clock()
        data = os.path.join(HERE, "data")
        bot = Bot(api, tg, Journal(os.path.join(data, "journal.csv")), clock,
                  os.path.join(data, "position.json"),
                  DepthFeed(env("UPSTOX_ANALYTICS_TOKEN")))
        today = clock.now().date()
        if args.report:
            bot.weekly(today)
        elif args.check:
            spot = api.quote(NIFTY)
            con = S.pick_contract(api.contracts(), spot["ltp"], "CE", today)
            q = api.quote(con["instrument_key"])
            fut = api.futures_key(today)
            bot.feed.start()
            bot.feed.subscribe(con["instrument_key"])
            live = bot.feed.next(15)
            ws = (f"WebSocket OK\nBids {S.depth_text(live['bids'], 'sell')}\n"
                  f"Asks {S.depth_text(live['asks'], 'buy')}" if live
                  else "WebSocket FAILED: no depth in 15 s (run during market hours)")
            bot.feed.stop()
            ok = tg.send(f"CHECK OK\nNIFTY {spot['ltp']}\n{con['trading_symbol']} bid {q['bid']} "
                         f"ask {q['ask']}, lot {con['lot_size']}\nFutures {fut}, "
                         f"candles today: {len(api.candles(fut))}\nHoliday today: {api.is_holiday(today)}\n{ws}")
            sys.exit(0 if ok and live else 1)
        else:
            bot.run()
    except Exception as e:
        tg.send(f"BOT ERROR: {type(e).__name__}: {str(e)[:300]}")
        raise


if __name__ == "__main__":
    main()
