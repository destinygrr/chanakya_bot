"""Offline tests with a fake broker and clock."""
import tempfile
import unittest
from datetime import date, datetime, timedelta

import strategy as S
from upstox_client.feeder.proto import MarketDataFeedV3_pb2 as pb
from bot import IST, Bot
from compare_futures import compare
from feed import DepthFeed
from journal import Journal


class FakeClock:
    def __init__(self, start):
        self.t = datetime.fromisoformat(start).replace(tzinfo=IST)

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)


def candles(step):
    return [[f"2027-01-01T15:{m:02d}:00+05:30", 25000 + step * m, 25001 + step * m,
             24999 + step * m, 25000 + step * (m + 1), 1000, 0] for m in range(22)]


class FakeApi:
    def __init__(self, step, bids):
        self.step, self.bids = step, list(bids)

    def is_holiday(self, d):
        return False

    def futures_key(self, d):
        return "FUT"

    def candles(self, k):
        return candles(self.step)

    def contracts(self):
        return [{"expiry": "2027-01-05", "instrument_type": t, "strike_price": k, "lot_size": 65,
                 "instrument_key": f"{k}{t}", "trading_symbol": f"NIFTY {k} {t}"}
                for k in (24950, 25000, 25050) for t in ("CE", "PE")]

    def quote(self, key):
        if key.startswith("NSE_INDEX"):
            return {"ltp": 25004, "bid": 0, "ask": 0}
        raise AssertionError("REST should not be used while the stream is live")


class FakeFeed:
    def __init__(self, api, clock):
        self.api, self.clock, self.book = api, clock, None

    def start(self):
        pass

    def stop(self):
        pass

    def subscribe(self, key):
        self.book = None

    def next(self, timeout):
        self.clock.sleep(1)
        b = self.api.bids
        bid = b.pop(0) if len(b) > 1 else b[0]
        self.book = {"bids": [(bid, 500)], "asks": [(bid + 0.5, 500)], "source": "WEBSOCKET"}
        return self.book

    def latest(self, max_age):
        return self.book


class FakeTg:
    def __init__(self):
        self.msgs, self.files = [], []

    def send(self, t):
        self.msgs.append(t)

    def send_later(self, t):
        self.send(t)

    def send_file(self, p, c):
        self.files.append(p)


class Tests(unittest.TestCase):
    def session(self, step, bids, start="2027-01-01T15:00:00", folder=None):
        folder = folder or tempfile.mkdtemp()
        tg, j = FakeTg(), Journal(folder + "/journal.csv")
        api, clock = FakeApi(step, bids), FakeClock(start)
        Bot(api, tg, j, clock, folder + "/position.json", FakeFeed(api, clock)).run()
        return j.rows(), tg, folder

    def test_target_and_friday_csv(self):
        rows, tg, _ = self.session(2, [100, 105, 125])
        self.assertEqual((rows[0]["type"], rows[0]["exit_reason"], rows[0]["qty"]), ("CE", "TARGET", "65"))
        self.assertEqual(len(tg.files), 1)

    def test_stop_then_drawdown_and_no_duplicate(self):
        rows, _, d = self.session(-2, [100, 50])
        self.assertEqual((rows[0]["type"], rows[0]["exit_reason"]), ("PE", "SL HIT"))
        self.assertGreater(float(rows[0]["max_drawdown"]), 0)
        rows, _, _ = self.session(-2, [100, 50], folder=d)
        self.assertEqual(len(rows), 1)

    def test_time_exit(self):
        rows, _, _ = self.session(2, [100])
        self.assertEqual(rows[0]["exit_reason"], "TIME EXIT")
        self.assertEqual(rows[0]["exit_time"][:5], "15:38")

    def test_flat_and_late(self):
        self.assertEqual(self.session(0, [100])[0][0]["reason"], "FLAT signal")
        self.assertIn("after entry", self.session(2, [100], "2027-01-01T15:30:00")[0][0]["reason"])

    def test_sl_records_peak(self):
        rows, tg, _ = self.session(2, [100, 110, 54])
        r = rows[0]
        self.assertEqual((r["exit_reason"], r["qty"], r["locked"]), ("SL HIT", "65", "NO"))
        self.assertEqual(float(r["peak_mtm"]), 617.5)
        self.assertTrue(any("SL HIT" in m and "PEAK MTM ₹617.50" in m for m in tg.msgs))

    def test_profit_lock(self):
        rows, tg, _ = self.session(2, [100, 118, 119, 117])
        r = rows[0]
        self.assertEqual((r["exit_reason"], r["locked"]), ("PROFIT-LOCK SL HIT", "YES"))
        self.assertEqual(float(r["sl"]), 117.45)
        self.assertTrue(any("PROFIT LOCK ON" in m for m in tg.msgs))

    def test_stop_price(self):
        self.assertEqual(S.price_at(150, -3000, 65), 103.85)

    def test_expiry_day_buys_next_week(self):
        cons = [{"expiry": e, "instrument_type": "CE", "strike_price": k}
                for e in ("2026-12-29", "2027-01-05", "2027-01-12") for k in (25000, 25050)]
        c = S.pick_contract(cons, 25040, "CE", date(2026, 12, 29))
        self.assertEqual((c["expiry"], c["strike_price"]), ("2027-01-05", 25050))

    def test_total_loss_limit(self):
        d = tempfile.mkdtemp()
        j = Journal(d + "/journal.csv")
        j.add({"date": "2026-12-31", "status": "TRADE", "net_pnl": -2500, "exit_reason": "SL HIT"})
        rows, _, _ = self.session(2, [100, 90], folder=d)
        self.assertEqual(rows[-1]["exit_reason"], "TOTAL LOSS LIMIT SL HIT")
        d = tempfile.mkdtemp()
        Journal(d + "/journal.csv").add({"date": "2026-12-31", "status": "TRADE", "net_pnl": -3100,
                                         "exit_reason": "SL HIT"})
        rows, _, _ = self.session(2, [100], folder=d)
        self.assertIn("reached", rows[-1]["reason"])

    def test_fill_walks_depth(self):
        asks = [(101.0, 100), (100.0, 25), (100.5, 20)]
        self.assertEqual(S.fill(asks, 65, "buy"), round((25 * 100 + 20 * 100.5 + 20 * 101) / 65, 4))
        self.assertEqual(S.fill([(99.0, 100), (99.5, 65)], 65, "sell"), 99.5)
        self.assertIsNone(S.fill([(100.0, 10)], 65, "buy"))

    def test_websocket_message_has_5_levels(self):
        msg = pb.FeedResponse()
        levels = msg.feeds["K"].fullFeed.marketFF.marketLevel.bidAskQuote
        for i in range(5):
            levels.add(bidP=100 - i, bidQ=65, askP=101 + i, askQ=130)
        feed = DepthFeed("token")
        feed.subscribe("K")
        feed._on_message(msg.SerializeToString())
        book = feed.next(1)
        self.assertEqual((len(book["bids"]), len(book["asks"])), (5, 5))
        self.assertEqual((book["bids"][0], book["asks"][0]), ((100.0, 65), (101.0, 130)))

    def test_expiry_compare(self):
        d = tempfile.mkdtemp()
        ms = lambda x: datetime.fromisoformat(x + "T23:59:00+05:30").timestamp() * 1000
        items = [{"instrument_type": "FUT", "expiry": ms(e), "instrument_key": e, "trading_symbol": e}
                 for e in ("2026-12-29", "2027-01-26")]
        tg, clock = FakeTg(), FakeClock("2026-12-29T15:05:00")
        args = (FakeApi(2, [100]), tg, items, d + "/c.csv")
        j = Journal(d + "/j.csv")
        compare(*args, date(2026, 12, 28), j, now=clock.now, sleep=clock.sleep)
        self.assertEqual(tg.msgs, [])
        for _ in range(2):  # the backup run must not send twice
            compare(*args, date(2026, 12, 29), j, now=clock.now, sleep=clock.sleep)
        self.assertEqual((len(tg.msgs), len(tg.files)), (1, 1))
        self.assertIn("MONTHLY", tg.msgs[0])
        self.assertIn("Same decision: YES", tg.msgs[0])
        self.assertGreaterEqual(clock.now().strftime("%H:%M"), "15:41")


if __name__ == "__main__":
    unittest.main()
