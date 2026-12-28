"""Read-only Upstox client (GET requests only, no order code)."""
import gzip
import json
import time
from datetime import datetime
from urllib.parse import quote

import requests

BASE = "https://api.upstox.com"
NIFTY = "NSE_INDEX|Nifty 50"
INSTRUMENTS = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"


class Upstox:
    def __init__(self, token):
        if not token:
            raise SystemExit("UPSTOX_ANALYTICS_TOKEN is missing")
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Accept": "application/json"})

    def _get(self, path, params=None, tries=3):
        for i in range(tries):
            try:
                r = self.s.get(BASE + path, params=params, timeout=10)
                r.raise_for_status()
                return r.json()["data"]
            except (requests.RequestException, KeyError, ValueError):
                if i == tries - 1:
                    raise
                time.sleep(1 + i)

    def is_holiday(self, day):
        for h in self._get("/v2/market/holidays"):
            if (h.get("date") == day.isoformat() and h.get("holiday_type") == "TRADING_HOLIDAY"
                    and {"NSE", "NFO"} & set(h.get("closed_exchanges") or [])):
                return True
        return False

    def contracts(self):
        return self._get("/v2/option/contract", {"instrument_key": NIFTY})

    def quote(self, key):
        data = self._get("/v2/market-quote/quotes", {"instrument_key": key})
        q = next(iter(data.values()))
        depth = q.get("depth") or {}
        buy, sell = depth.get("buy") or [{}], depth.get("sell") or [{}]
        def levels(side):
            return [(x["price"], x["quantity"]) for x in side if x.get("price") and x.get("quantity")]

        return {"bids": levels(buy), "asks": levels(sell), "source": "REST",
                "ltp": q.get("last_price") or 0.0,
                "bid": buy[0].get("price") or 0.0,
                "ask": sell[0].get("price") or 0.0}

    def futures_key(self, today):
        r = requests.get(INSTRUMENTS, timeout=60)
        r.raise_for_status()
        futs = []
        for x in json.loads(gzip.decompress(r.content)):
            if (x.get("segment") == "NSE_FO" and x.get("instrument_type") == "FUT"
                    and x.get("underlying_symbol") == "NIFTY"):
                expiry = datetime.fromtimestamp(x["expiry"] / 1000).date()
                if expiry >= today:
                    futs.append((expiry, x["instrument_key"]))
        if not futs:
            raise RuntimeError("No NIFTY futures contract found")
        return min(futs)[1]

    def candles(self, key):
        """Today's 1-minute candles, oldest first: [ts, o, h, l, c, volume, oi]."""
        data = self._get(f"/v3/historical-candle/intraday/{quote(key, safe='')}/minutes/1")
        return sorted(data["candles"], key=lambda c: c[0])
