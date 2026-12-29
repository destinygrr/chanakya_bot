"""Expiry-day study: compare the signal from the two nearest NIFTY futures.
Read-only. Runs after the bot; does nothing on non-expiry days. --force = run now, save nothing."""
import csv
import gzip
import json
import os
import sys
import time
from datetime import datetime

import requests

import config as C
import strategy as S
from bot import HERE, IST, load_env
from journal import Journal
from notify import Telegram
from upstox import INSTRUMENTS, Upstox

RUN_AFTER = "15:41"
FIELDS = "date expiry_type near near_volume near_score near_side next next_volume next_score next_side same".split()


def instruments():
    r = requests.get(INSTRUMENTS, timeout=60)
    r.raise_for_status()
    return [x for x in json.loads(gzip.decompress(r.content))
            if x.get("segment") == "NSE_FO" and x.get("underlying_symbol") == "NIFTY"]


def day_of(x):
    return datetime.fromtimestamp(x["expiry"] / 1000, IST).date()


def history(path):
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def compare(api, tg, items, path, today, journal, force=False, now=lambda: datetime.now(IST), sleep=time.sleep):
    expiring = [x for x in items if x.get("instrument_type") in ("CE", "PE", "FUT") and day_of(x) == today]
    rows = history(path)
    if not force and (not expiring or any(r["date"] == today.isoformat() for r in rows)):
        print("Futures comparison: not an expiry day, or already done.")
        return
    while not force and now().strftime("%H:%M") < RUN_AFTER:
        sleep(30)
    kind = "MONTHLY" if any(x["instrument_type"] == "FUT" for x in expiring) else "WEEKLY" if expiring else "TEST"
    futs = sorted((x for x in items if x.get("instrument_type") == "FUT" and day_of(x) >= today), key=day_of)[:2]
    if len(futs) < 2:
        raise RuntimeError("Need two NIFTY futures contracts")
    row, lines = {"date": today.isoformat(), "expiry_type": kind}, []
    for tag, fut in zip(("near", "next"), futs):
        candles = api.candles(fut["instrument_key"])
        volume = sum(c[5] for c in candles if "15:00" <= c[0][11:16] < C.SIGNAL)
        sig = S.signal(candles)  # raises if data is incomplete, so nothing false is recorded
        name = fut.get("trading_symbol") or fut["instrument_key"]
        side = sig["side"] or "NO TRADE"
        row.update({tag: name, f"{tag}_volume": volume, f"{tag}_score": sig["score"], f"{tag}_side": side})
        lines.append(f"{name}\n  Volume {volume:,} | Score {sig['score']} | {side}")
    row["same"] = "YES" if row["near_side"] == row["next_side"] else "NO"
    ratio = f"{row['next_volume'] / row['near_volume']:.2f}x" if row["near_volume"] else "n/a"
    bot_row = next((r for r in journal.rows() if r["date"] == today.isoformat()), None)
    bot = ("no journal entry" if not bot_row else
           f"{bot_row['type']} trade, net ₹{float(bot_row['net_pnl']):,.2f}" if bot_row["status"] == "TRADE"
           else f"no trade ({bot_row['reason']})")
    text = (f"FUTURES CHECK ({kind} expiry) {today:%d-%b-%Y}\n" + "\n".join(lines) +
            f"\nNext/near volume: {ratio}\nSame decision: {row['same']}\nBot: {bot}")
    if force:
        tg.send(text + "\n(test run, not saved)")
        return
    rows.append(row)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS)
        w.writeheader()
        w.writerows(rows)
    for k in ("MONTHLY", "WEEKLY"):
        part = [r for r in rows if r["expiry_type"] == k]
        if part:
            text += f"\n{k.title()} expiries so far: {len(part)}, differed: {sum(r['same'] == 'NO' for r in part)}"
    tg.send(text)
    tg.send_file(path, "Expiry-day futures comparison")


def main():
    load_env()
    env = os.environ.get
    tg = Telegram(env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID"))
    try:
        data = os.path.join(HERE, "data")
        compare(Upstox(env("UPSTOX_ANALYTICS_TOKEN")), tg, instruments(),
                os.path.join(data, "futures_compare.csv"), datetime.now(IST).date(),
                Journal(os.path.join(data, "journal.csv")), force="--force" in sys.argv)
    except Exception as e:
        tg.send(f"FUTURES CHECK FAILED: {type(e).__name__}: {str(e)[:200]}")
        raise


if __name__ == "__main__":
    main()
