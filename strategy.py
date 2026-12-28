"""Signal, contract choice, position size and charges. Pure functions."""
import math

import config as C


def clip(x):
    return max(-100.0, min(100.0, x))


def signal(candles):
    """Uses NIFTY futures candles 15:00-15:21 (all closed by 15:22)."""
    win = [c for c in candles if "15:00" <= c[0][11:16] < C.SIGNAL]
    last = [c for c in win if c[0][11:16] >= "15:17"]
    if len(win) < 18 or len(last) < 4:
        raise ValueError(f"Not enough candles ({len(win)})")
    volume = sum(c[5] for c in win)
    if volume <= 0:
        raise ValueError("No futures volume")
    close = win[-1][4]
    vwap = sum((c[2] + c[3] + c[4]) / 3 * c[5] for c in win) / volume
    cpm = clip(300 * (close / win[0][1] - 1) * 100 + 500 * (close / vwap - 1) * 100)
    battle = clip(1000 * (close / last[0][1] - 1) * 100)
    score = 0.5 * cpm + 0.5 * battle
    side = "CE" if score >= C.THRESHOLD else "PE" if score <= -C.THRESHOLD else None
    return {"cpm": round(cpm, 2), "battle": round(battle, 2), "score": round(score, 2), "side": side}


def pick_contract(contracts, spot, side, today):
    iso = today.isoformat()
    ok = (lambda e: e > iso) if C.SKIP_EXPIRY_DAY_CONTRACT else (lambda e: e >= iso)
    expiry = min(c["expiry"] for c in contracts if ok(c["expiry"]))
    pool = [c for c in contracts if c["expiry"] == expiry and c["instrument_type"] == side]
    return min(pool, key=lambda c: abs(c["strike_price"] - spot))


def charges(entry, exit_, qty, orders=2):
    buy, sell = entry * qty, exit_ * qty
    turnover = buy + sell
    brokerage = C.BROKERAGE_PER_ORDER * orders
    txn = turnover * C.EXCHANGE_TXN_PCT / 100
    sebi = turnover * C.SEBI_PCT / 100
    tax = (brokerage + txn + sebi) * C.GST_PCT / 100
    stt = sell * C.STT_SELL_PCT / 100
    stamp = buy * C.STAMP_BUY_PCT / 100
    return round(brokerage + txn + sebi + tax + stt + stamp, 2)


def price_at(entry, mtm, qty):
    """Premium at which MTM equals `mtm`, rounded up to the 0.05 tick."""
    return round(max(0.05, math.ceil((entry + mtm / qty) * 20 - 1e-6) / 20), 2)


def fill(levels, qty, side):
    """Average price for `qty` across the depth: 'buy' takes lowest asks first,
    'sell' takes highest bids first. None if the shown quantity is not enough."""
    left, value = qty, 0.0
    for price, available in sorted(levels, reverse=(side == "sell")):
        take = min(left, available)
        value += take * price
        left -= take
        if not left:
            return round(value / qty, 4)
    return None


def depth_text(levels, side):
    return " | ".join(f"{p}x{q}" for p, q in sorted(levels, reverse=(side == "sell"))[:5])
